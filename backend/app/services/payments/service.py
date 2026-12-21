import asyncio
import hashlib
import hmac
import ipaddress
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ConflictException, NotFoundException, ValidationException
from app.models.payment import Payment, PaymentIdempotencyKey, Wallet
from app.repositories.storage import PaymentRepository, WalletRepository
from app.schemas.payment import PaymentResponse, WalletResponse

logger = logging.getLogger(__name__)
MAX_RETRIES = 3
RETRY_BASE_DELAY = 1.0


class IdempotencyService:
    """Service for handling idempotent payment operations."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_or_create_idempotency_key(
        self,
        user_id: UUID,
        idempotency_key: str
    ) -> PaymentIdempotencyKey | None:
        """Get existing idempotency key or create new one."""
        result = await self.db.execute(
            select(PaymentIdempotencyKey).where(
                PaymentIdempotencyKey.idempotency_key == idempotency_key,
                PaymentIdempotencyKey.user_id == user_id
            )
        )
        existing = result.scalar_one_or_none()

        if existing:
            return existing

        new_key = PaymentIdempotencyKey(
            user_id=user_id,
            idempotency_key=idempotency_key,
            created_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(hours=24)
        )
        self.db.add(new_key)
        return new_key

    async def check_and_set_idempotency(
        self,
        user_id: UUID,
        idempotency_key: str,
        request_hash: str,
        response_data: dict | None = None,
        status_code: int | None = None
    ) -> tuple[bool, dict | None]:
        """
        Check idempotency and store response if new.

        Returns:
            tuple: (is_duplicate, cached_response)
        """
        key_record = await self.get_or_create_idempotency_key(user_id, idempotency_key)
        if not key_record:
            return False, None

        # If already processed, return cached response
        if key_record.response_data:
            return True, key_record.response_data

        # Store request hash and response for future idempotent requests
        key_record.request_hash = request_hash
        key_record.response_data = response_data
        key_record.status_code = status_code
        key_record.processed_at = datetime.now(UTC)

        return False, None


def generate_request_hash(payload: dict) -> str:
    """Generate SHA256 hash of request payload for idempotency validation."""
    import json
    canonical = json.dumps(payload, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


class YooKassaClient:
    BASE_URL = "https://api.yookassa.ru/v3"

    def __init__(self):
        self.shop_id = settings.YOOKASSA_SHOP_ID
        self.secret_key = settings.YOOKASSA_SECRET_KEY
        self.webhook_secret = settings.YOOKASSA_WEBHOOK_SECRET
        self.return_url = settings.YOOKASSA_RETURN_URL

    async def create_payment(
        self,
        amount: float,
        currency: str = "RUB",
        description: str = "",
        idempotency_key: str | None = None,
        metadata: dict | None = None,
    ) -> dict:
        if not self.shop_id or not self.secret_key:
            return {
                "id": f"mock_{UUID(int=0).hex}",
                "status": "pending",
                "amount": {"value": f"{amount:.2f}", "currency": currency},
                "confirmation": {"confirmation_url": "http://localhost:8000/mock-payment"},
            }

        async with httpx.AsyncClient(timeout=30) as client:
            last_error: Exception | None = None
            for attempt in range(MAX_RETRIES):
                try:
                    response = await client.post(
                        f"{self.BASE_URL}/payments",
                        auth=(self.shop_id, self.secret_key),
                        headers={
                            "Content-Type": "application/json",
                            "Idempotence-Key": idempotency_key or f"payment_{datetime.now(UTC).timestamp()}",
                        },
                        json={
                            "amount": {"value": f"{amount:.2f}", "currency": currency},
                            "description": description,
                            "confirmation": {"type": "redirect", "return_url": self.return_url},
                            "capture": True,
                            "metadata": metadata or {},
                        },
                    )
                    data = response.json()
                    if response.status_code >= 400:
                        raise ValidationException(f"YooKassa error: {data}")
                    return data
                except (httpx.HTTPError, httpx.TimeoutException) as e:
                    last_error = e
                    if attempt < MAX_RETRIES - 1:
                        delay = RETRY_BASE_DELAY * (2 ** attempt)
                        logger.warning("YooKassa create_payment retry %d/%d after %s: %s", attempt + 1, MAX_RETRIES, delay, e)
                        await asyncio.sleep(delay)
                    else:
                        raise ValidationException(f"YooKassa API failed after {MAX_RETRIES} retries: {e}") from e
            raise ValidationException(f"YooKassa API failed: {last_error}") from last_error

    async def get_payment(self, payment_id: str) -> dict:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(
                f"{self.BASE_URL}/payments/{payment_id}",
                auth=(self.shop_id, self.secret_key),
            )
            data = response.json()
            if response.status_code >= 400:
                raise ValidationException(f"YooKassa error: {data}")
            return data

    def allowed_ip_networks(self) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
        """Parse YOOKASSA_WEBHOOK_ALLOWED_IPS into network objects."""
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for chunk in settings.YOOKASSA_WEBHOOK_ALLOWED_IPS.split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            try:
                networks.append(ipaddress.ip_network(chunk, strict=False))
            except ValueError:
                logger.warning("Invalid CIDR in YOOKASSA_WEBHOOK_ALLOWED_IPS: %s", chunk)
        return networks

    def verify_webhook_source(self, client_ip: str | None) -> bool:
        """Verify the notification originated from an official YooKassa IP range.

        YooKassa authenticates notifications by source IP, not by signature.
        Returns True when the allowlist is empty (check disabled).
        """
        networks = self.allowed_ip_networks()
        if not networks:
            return True
        if not client_ip:
            return False
        try:
            addr = ipaddress.ip_address(client_ip)
        except ValueError:
            return False
        return any(addr in net for net in networks)

    def verify_webhook_signature(self, body_bytes: bytes, signature: str | None) -> bool:
        # YooKassa does not sign notifications. HMAC is an optional extra layer
        # that only applies when YOOKASSA_WEBHOOK_SECRET is explicitly configured.
        if not self.webhook_secret:
            return True
        if not signature:
            return False
        expected = hmac.new(
            self.webhook_secret.encode(),
            body_bytes,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature)


class WalletService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.wallet_repo = WalletRepository(db)

    async def get_or_create_wallet(self, user_id: UUID) -> Wallet:
        wallet = await self.wallet_repo.get_by_user_id(user_id)
        if wallet is None:
            wallet = Wallet(user_id=user_id, balance_rub=0, bonus_balance=0)
            await self.wallet_repo.create(wallet)
            await self.db.commit()
        return wallet

    async def get_wallet(self, user_id: UUID) -> WalletResponse:
        wallet = await self.get_or_create_wallet(user_id)
        return WalletResponse.model_validate(wallet)

    async def get_wallet_with_lock(self, user_id: UUID, nowait: bool = False) -> Wallet:
        """
        Получить кошелек с row-level блокировкой для предотвращения race conditions.

        Args:
            user_id: ID пользователя
            nowait: Если True, выбросить исключение при невозможности получить блокировку

        Returns:
            Wallet объект с активной транзакционной блокировкой
        """
        from sqlalchemy import select

        from app.models.payment import Wallet as WalletModel

        # Используем for_update с опцией nowait для немедленной ошибки при блокировке
        stmt = select(WalletModel).where(
            WalletModel.user_id == user_id
        ).with_for_update(nowait=nowait, skip_locked=False)

        result = await self.db.execute(stmt)
        wallet = result.scalar_one_or_none()

        if wallet is None:
            # Создаем новый кошелек если не существует
            wallet = Wallet(user_id=user_id, balance_rub=0, bonus_balance=0)
            self.db.add(wallet)
            await self.db.flush()

        return wallet

    async def credit(self, user_id: UUID, amount: float, bonus: bool = False) -> WalletResponse:
        wallet = await self.get_or_create_wallet(user_id)
        if bonus:
            wallet.bonus_balance = (wallet.bonus_balance or 0) + amount
        else:
            wallet.balance_rub = (wallet.balance_rub or 0) + amount
        wallet.updated_at = datetime.now(UTC)
        await self.db.commit()
        return WalletResponse.model_validate(wallet)

    async def debit(self, user_id: UUID, amount: float, use_row_lock: bool = True) -> WalletResponse:
        """
        Списать средства с кошелька с поддержкой row-level locking.

        Args:
            user_id: ID пользователя
            amount: Сумма для списания
            use_row_lock: Использовать ли row-level блокировку (рекомендуется True)
        """
        from sqlalchemy import select

        from app.models.payment import Wallet as WalletModel

        if use_row_lock:
            # Атомарная операция с row-level блокировкой
            stmt = select(WalletModel).where(
                WalletModel.user_id == user_id,
                WalletModel.balance_rub >= amount
            ).with_for_update(nowait=False, skip_locked=False)

            result = await self.db.execute(stmt)
            wallet = result.scalar_one_or_none()

            if wallet is None:
                # Проверяем, существует ли вообще кошелек
                check_stmt = select(WalletModel).where(WalletModel.user_id == user_id)
                check_result = await self.db.execute(check_stmt)
                if check_result.scalar_one_or_none() is None:
                    raise ValidationException("Кошелек не найден")
                raise ValidationException("Недостаточно средств на кошельке")

            wallet.balance_rub = wallet.balance_rub - amount
            wallet.updated_at = datetime.now(UTC)
        else:
            # Старый вариант без явной блокировки (для обратной совместимости)
            result = await self.db.execute(
                update(WalletModel)
                .where(WalletModel.user_id == user_id, WalletModel.balance_rub >= amount)
                .values(balance_rub=WalletModel.balance_rub - amount)
                .returning(WalletModel)
            )
            updated = result.one_or_none()
            if updated is None:
                raise ValidationException("Недостаточно средств на кошельке")
            wallet = updated[0]

        await self.db.commit()
        return WalletResponse.model_validate(wallet)

    async def debit_bonus(self, user_id: UUID, amount: float, use_row_lock: bool = True) -> WalletResponse:
        """
        Списать бонусные средства с кошелька с поддержкой row-level locking.

        Args:
            user_id: ID пользователя
            amount: Сумма для списания
            use_row_lock: Использовать ли row-level блокировку
        """
        from sqlalchemy import select

        from app.models.payment import Wallet as WalletModel

        if use_row_lock:
            stmt = select(WalletModel).where(
                WalletModel.user_id == user_id,
                WalletModel.bonus_balance >= amount,
            ).with_for_update(nowait=False, skip_locked=False)

            result = await self.db.execute(stmt)
            wallet = result.scalar_one_or_none()

            if wallet is None:
                check_stmt = select(WalletModel).where(WalletModel.user_id == user_id)
                check_result = await self.db.execute(check_stmt)
                if check_result.scalar_one_or_none() is None:
                    raise ValidationException("Кошелек не найден")
                raise ValidationException("Недостаточно бонусных средств на кошельке")

            wallet.bonus_balance = wallet.bonus_balance - amount
            wallet.updated_at = datetime.now(UTC)
        else:
            result = await self.db.execute(
                update(WalletModel)
                .where(
                    WalletModel.user_id == user_id,
                    WalletModel.bonus_balance >= amount,
                )
                .values(bonus_balance=WalletModel.bonus_balance - amount)
                .execution_options(synchronize_session="fetch")
                .returning(WalletModel)
            )
            updated = result.one_or_none()
            if updated is None:
                raise ValidationException("Недостаточно бонусных средств на кошельке")
            wallet = updated[0]

        await self.db.commit()
        return WalletResponse.model_validate(wallet)

    async def transfer_to_bonus(
        self,
        user_id: UUID,
        amount: float,
        use_row_lock: bool = True
    ) -> WalletResponse:
        """
        Перевести средства с основного баланса на бонусный.

        Args:
            user_id: ID пользователя
            amount: Сумма для перевода
            use_row_lock: Использовать ли row-level блокировку
        """
        from sqlalchemy import select

        from app.models.payment import Wallet as WalletModel

        if use_row_lock:
            # Блокируем кошелек для атомарной операции
            stmt = select(WalletModel).where(
                WalletModel.user_id == user_id,
                WalletModel.balance_rub >= amount
            ).with_for_update(nowait=False, skip_locked=False)

            result = await self.db.execute(stmt)
            wallet = result.scalar_one_or_none()

            if wallet is None:
                check_stmt = select(WalletModel).where(WalletModel.user_id == user_id)
                check_result = await self.db.execute(check_stmt)
                if check_result.scalar_one_or_none() is None:
                    raise ValidationException("Кошелек не найден")
                raise ValidationException("Недостаточно средств на кошельке")

            # Выполняем перевод в рамках одной транзакции
            wallet.balance_rub = wallet.balance_rub - amount
            wallet.bonus_balance = (wallet.bonus_balance or 0) + amount
            wallet.updated_at = datetime.now(UTC)
        else:
            # Без явной блокировки
            result = await self.db.execute(
                update(WalletModel)
                .where(
                    WalletModel.user_id == user_id,
                    WalletModel.balance_rub >= amount
                )
                .values(
                    balance_rub=WalletModel.balance_rub - amount,
                    bonus_balance=WalletModel.bonus_balance + amount,
                    updated_at=datetime.now(UTC)
                )
                .returning(WalletModel)
            )
            updated = result.one_or_none()
            if updated is None:
                raise ValidationException("Недостаточно средств на кошельке")
            wallet = updated[0]

        await self.db.commit()
        return WalletResponse.model_validate(wallet)


class PaymentService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.payment_repo = PaymentRepository(db)
        self.wallet_repo = WalletRepository(db)
        self.yookassa = YooKassaClient()
        self.wallet_service = WalletService(db)
        self.idempotency_service = IdempotencyService(db)

    async def create_payment(
        self,
        user_id: UUID,
        project_id: UUID,
        amount: float,
        method: str = "bank_card",
        idempotency_key: str | None = None
    ) -> PaymentResponse:
        """
        Create payment with idempotency support.

        Args:
            user_id: User ID
            project_id: Project ID to pay for
            amount: Payment amount in RUB
            method: Payment method
            idempotency_key: Optional key for idempotent requests

        Returns:
            PaymentResponse with payment details and confirmation URL
        """
        # Generate idempotency key if not provided
        if idempotency_key is None:
            idempotency_key = f"{user_id}:{project_id}:{datetime.now(UTC).timestamp()}"

        # Prepare request payload for hashing
        request_payload = {
            "user_id": str(user_id),
            "project_id": str(project_id),
            "amount": amount,
            "method": method
        }
        request_hash = generate_request_hash(request_payload)

        # Check for duplicate request
        is_duplicate, cached_response = await self.idempotency_service.check_and_set_idempotency(
            user_id=user_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash
        )

        if is_duplicate and cached_response:
            # Return cached response for duplicate request
            return PaymentResponse(**cached_response)

        # Check for existing paid project
        from app.repositories.projects import ProjectRepository
        project_repo = ProjectRepository(self.db)
        project = await project_repo.get_by_id(project_id, user_id)
        if project is None:
            raise NotFoundException("Проект не найден")

        if project.paid_rub and project.paid_rub > 0:
            raise ConflictException("Оплата для этого проекта уже существует")

        # Check for existing successful payment
        from sqlalchemy import select

        from app.models.payment import Payment as PaymentModel
        existing_paid = await self.db.execute(
            select(PaymentModel).where(
                PaymentModel.project_id == project_id,
                PaymentModel.user_id == user_id,
                PaymentModel.status == "paid",
            )
        )
        if existing_paid.scalar_one_or_none() is not None:
            raise ConflictException("Оплата для этого проекта уже существует")

        # Create new payment record
        payment = PaymentModel(
            user_id=user_id,
            project_id=project_id,
            provider_id=UUID(int=0),
            status="pending",
            method=method,
            amount_rub=amount,
            bonus_amount_rub=0,
            discount_rub=0,
            provider_payload={},
            idempotency_key=idempotency_key,
        )
        await self.payment_repo.create(payment)
        await self.db.commit()

        yookassa_payment = await self.yookassa.create_payment(
            amount=amount,
            description=f"Поздравление #{project_id}",
            idempotency_key=str(payment.id),
            metadata={"payment_id": str(payment.id), "project_id": str(project_id)},
        )

        payment.external_payment_id = yookassa_payment.get("id")
        payment.provider_payload = yookassa_payment
        confirmation_url = yookassa_payment.get("confirmation", {}).get("confirmation_url")

        # Build response
        response_data = {
            "id": str(payment.id),
            "user_id": str(payment.user_id),
            "project_id": str(payment.project_id),
            "status": payment.status,
            "amount_rub": payment.amount_rub,
            "method": payment.method,
            "created_at": payment.created_at,
        }
        if confirmation_url:
            response_data["confirmation_url"] = confirmation_url

        # Store response for idempotency
        await self.idempotency_service.check_and_set_idempotency(
            user_id=user_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            response_data=response_data,
            status_code=200
        )

        await self.db.commit()

        response = PaymentResponse.model_validate(payment)
        if confirmation_url:
            response.confirmation_url = confirmation_url
        return response

    async def handle_webhook(
        self,
        raw_body: bytes,
        body: dict,
        signature: str | None = None,
        client_ip: str | None = None,
    ) -> dict:
        # 1) Source IP allowlist (the authentication method YooKassa actually uses).
        if settings.YOOKASSA_WEBHOOK_ENFORCE_IP and not self.yookassa.verify_webhook_source(client_ip):
            logger.warning("Rejected YooKassa webhook from untrusted IP: %s", client_ip)
            raise ValidationException("Webhook source IP is not allowed")

        # 2) Optional HMAC layer — only enforced when a secret is configured.
        if not self.yookassa.verify_webhook_signature(raw_body, signature):
            logger.warning("Rejected YooKassa webhook: invalid signature")
            raise ValidationException("Invalid webhook signature")

        from app.services.payments.checkout import CheckoutService, money

        event = body.get("event") or "payment.updated"
        obj = body.get("object") or {}
        remote_id = obj.get("id")
        status = str(obj.get("status") or "").lower()

        metadata_payment_id = body.get("metadata", {}).get("payment_id")
        payment = None
        if metadata_payment_id:
            try:
                payment_id = UUID(metadata_payment_id)
            except (ValueError, AttributeError):
                payment_id = None
            if payment_id is not None:
                payment = await self.db.scalar(
                    select(Payment).where(Payment.id == payment_id).with_for_update()
                )
        if payment is None and remote_id:
            payment = await self.db.scalar(
                select(Payment)
                .where(Payment.external_payment_id == remote_id)
                .with_for_update()
            )

        if payment is None:
            logger.warning("YooKassa webhook for unknown payment: %s", remote_id)
            return {"received": True, "status": "ignored"}

        # Never trust notification contents alone: compare id, amount, currency
        # and status with the payment object from YooKassa's API.
        if settings.YOOKASSA_VERIFY_VIA_API:
            if not remote_id or not await self._verify_with_provider(payment, remote_id):
                logger.warning("YooKassa webhook mismatch for payment %s", payment.id)
                raise ValidationException("Webhook does not match the provider payment")
            # With API verification the provider state is authoritative; the
            # event type from the request body must not drive transitions.
            status = await self._provider_status(remote_id) or ""
            succeeded = status == "succeeded"
            canceled = status in ("canceled", "refunded")
            authorized = status == "waiting_for_capture"
        else:
            succeeded = event == "payment.succeeded" or status == "succeeded"
            canceled = event == "payment.canceled" or status in ("canceled", "refunded")
            authorized = (
                event == "payment.waiting_for_capture" or status == "waiting_for_capture"
            )

        rank = {
            "pending": 0,
            "waiting_for_capture": 1,
            "authorized": 2,
            "succeeded": 3,
            "paid": 3,
        }
        previous_status = payment.status
        current_rank = rank.get(payment.status, -1)

        # A newer notification must never be rolled back by an older one.
        if succeeded and current_rank < 3:
            payment.status = "paid"
            payment.paid_at = datetime.now(UTC)
            total = money(payment.amount_rub) + money(payment.bonus_amount_rub)
            if payment.project_id is None:
                await self._credit_once(payment, money(payment.amount_rub))
            else:
                from app.repositories.projects import ProjectRepository

                project_repo = ProjectRepository(self.db)
                project = await project_repo.get_by_id(payment.project_id, payment.user_id)
                if project is None:
                    raise ValidationException("Проект для оплаты не найден")
                project.paid_rub = float(total)
                await project_repo.update(project)

            from app.services.referrals.service import ReferralService

            await ReferralService(self.db).mark_referral_completed(payment.user_id)
        elif canceled and payment.status not in ("paid", "refunded", "failed"):
            payment.status = "failed"
            await CheckoutService(self.db).refund(payment, "Возврат бонусов при отмене оплаты")
        elif authorized and current_rank < 1:
            payment.status = "authorized"

        payment.provider_payload = body
        await self.db.commit()

        from app.services.webhooks import dispatch_webhook_event

        await dispatch_webhook_event(
            self.db,
            event,
            {
                "payment_id": str(payment.id),
                "user_id": str(payment.user_id),
                "status": payment.status,
                "amount_rub": float(payment.amount_rub),
            },
        )
        result_status = (
            "already_processed"
            if previous_status == "paid" and payment.status == "paid"
            else payment.status
        )
        return {"received": True, "payment_id": str(payment.id), "status": result_status}

    async def _provider_status(self, remote_id: str) -> str | None:
        remote = await self.yookassa.get_payment(remote_id)
        return str(remote.get("status") or "").lower() or None

    async def _verify_with_provider(self, payment: Payment, remote_id: str) -> bool:
        from app.services.payments.checkout import money

        remote = await self.yookassa.get_payment(remote_id)
        if str(remote.get("id")) != str(payment.external_payment_id or remote_id):
            return False
        amount_data = remote.get("amount") or {}
        # YooKassa is charged only the non-bonus part of the checkout.
        expected = money(payment.amount_rub)
        if money(amount_data.get("value")) != expected:
            return False
        if str(amount_data.get("currency") or "RUB").upper() != (payment.currency or "RUB"):
            return False
        return True

    async def _credit_once(self, payment: Payment, amount: Decimal) -> None:
        """Credit a top-up wallet at most once for a given payment."""
        from app.models.payment import LedgerTransaction
        from app.services.payments.checkout import money

        existing = await self.db.scalar(
            select(LedgerTransaction).where(
                LedgerTransaction.reference_id == payment.id,
                LedgerTransaction.type == "payment",
            )
        )
        if existing is not None:
            return
        wallet = await self.db.scalar(
            select(Wallet).where(Wallet.user_id == payment.user_id).with_for_update()
        )
        if wallet is None:
            wallet = Wallet(user_id=payment.user_id, balance_rub=0, bonus_balance=0)
            self.db.add(wallet)
            await self.db.flush()
        if amount > 0:
            wallet.balance_rub = float(money(wallet.balance_rub) + amount)
            wallet.updated_at = datetime.now(UTC)
        self.db.add(
            LedgerTransaction(
                user_id=payment.user_id,
                wallet_id=wallet.id,
                type="payment",
                amount_rub=float(amount),
                is_bonus=False,
                reason=f"Оплата {payment.id}",
                reference_id=payment.id,
            )
        )
        await self.db.flush()

    async def get_payment(self, payment_id: UUID, user_id: UUID | None = None) -> PaymentResponse:
        payment = await self.payment_repo.get_by_id(payment_id)
        if payment is None:
            raise NotFoundException("Платёж не найден")
        if user_id is not None and payment.user_id != user_id:
            raise NotFoundException("Платёж не найден")
        return PaymentResponse.model_validate(payment)
