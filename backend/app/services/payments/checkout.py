"""Single entry point for project checkout.

All amounts are computed with ``Decimal`` and persisted in whole rubles with
kopeck precision. Bonus debit, payment creation and project state changes live
in one transaction so a partial payment can never leave an inconsistent state.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictException, NotFoundException, ValidationException
from app.models.payment import LedgerTransaction, Payment, Wallet
from app.repositories.projects import ProjectRepository
from app.schemas.payment import PaymentCreate, PaymentResponse
from app.services.payments.service import YooKassaClient

logger = logging.getLogger(__name__)

Kopecks = Decimal("0.01")


def money(value: object) -> Decimal:
    """Convert a DB/JSON numeric value to a stable 2-decimal amount."""
    return Decimal(str(value or 0)).quantize(Kopecks, rounding=ROUND_HALF_UP)


class CheckoutService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.project_repo = ProjectRepository(db)
        self.yookassa = YooKassaClient()

    @staticmethod
    def _key(user_id: UUID, project_id: UUID, body: PaymentCreate) -> str:
        # Without a client key there is exactly one stable checkout attempt
        # per project: a retry after a timeout cannot debit bonuses twice.
        return body.idempotency_key or f"checkout:{user_id}:{project_id}"

    @staticmethod
    def _attempt_no(payment: Payment, base_key: str) -> int:
        """Return the attempt number for a client key, or 0 for foreign keys."""
        key = payment.idempotency_key or ""
        if key == base_key:
            return 1
        prefix = f"{base_key}:attempt:"
        if not key.startswith(prefix):
            return 0
        try:
            attempt = int(key[len(prefix):])
        except ValueError:
            return 0
        return attempt if attempt > 0 else 0

    @staticmethod
    def _response(payment: Payment) -> PaymentResponse:
        response = PaymentResponse.model_validate(payment)
        confirmation = (payment.provider_payload or {}).get("confirmation") or {}
        if confirmation.get("confirmation_url"):
            response.confirmation_url = confirmation["confirmation_url"]
        return response

    async def checkout(
        self,
        user_id: UUID,
        project_id: UUID,
        body: PaymentCreate,
        *,
        idempotency_key: str | None = None,
    ) -> PaymentResponse:
        if idempotency_key and not body.idempotency_key:
            body = body.model_copy(update={"idempotency_key": idempotency_key})
        key = self._key(user_id, project_id, body)

        payments_for_project = (
            await self.db.execute(
                select(Payment).where(
                    Payment.user_id == user_id,
                    Payment.project_id == project_id,
                )
            )
        ).scalars().all()
        matching = [
            payment
            for payment in payments_for_project
            if self._attempt_no(payment, key) > 0
        ]
        existing = (
            max(matching, key=lambda payment: self._attempt_no(payment, key))
            if matching
            else None
        )
        if existing is not None and existing.status in ("paid", "authorized"):
            return self._response(existing)
        if existing is not None and existing.status == "pending":
            if existing.external_payment_id:
                return self._response(existing)
            # The row was committed before the provider call, which failed.
            # Resume with the same Idempotence-Key (payment.id).
            return await self._submit_to_provider(existing, project_id)

        project = await self.project_repo.get_by_id(project_id, user_id)
        if project is None:
            raise NotFoundException("Проект не найден")
        if money(project.paid_rub) > 0:
            raise ConflictException("Оплата для этого проекта уже существует")
        paid_payment = await self.db.scalar(
            select(Payment).where(
                Payment.project_id == project_id,
                Payment.user_id == user_id,
                Payment.status == "paid",
            )
        )
        if paid_payment is not None:
            raise ConflictException("Оплата для этого проекта уже существует")

        price = money(project.price_rub)
        if price <= 0:
            raise ValidationException("Сумма оплаты должна быть больше нуля")

        wallet = await self.db.scalar(
            select(Wallet).where(Wallet.user_id == user_id).with_for_update()
        )
        if wallet is None:
            wallet = Wallet(user_id=user_id, balance_rub=0, bonus_balance=0)
            self.db.add(wallet)
            await self.db.flush()

        bonus = min(money(wallet.bonus_balance), price)
        remaining = price - bonus

        attempt_no = (
            self._attempt_no(existing, key) + 1 if existing is not None else 1
        )
        payment_key = key if attempt_no == 1 else f"{key}:attempt:{attempt_no}"
        payment = Payment(
            user_id=user_id,
            project_id=project_id,
            provider_id=uuid4(),
            status="pending",
            method=body.method,
            currency="RUB",
            amount_rub=float(remaining),
            bonus_amount_rub=float(bonus),
            discount_rub=0,
            provider_payload={},
            idempotency_key=payment_key,
        )
        try:
            self.db.add(payment)
            await self.db.flush()

            if bonus > 0:
                updated = await self.db.execute(
                    update(Wallet)
                    .where(Wallet.user_id == user_id, Wallet.bonus_balance >= float(bonus))
                    .values(bonus_balance=Wallet.bonus_balance - float(bonus))
                    .execution_options(synchronize_session=False)
                    .returning(Wallet.id)
                )
                if updated.scalar_one_or_none() is None:
                    raise ValidationException("Недостаточно бонусных средств на кошельке")
                # The bulk UPDATE does not synchronize the identity map; without a
                # refresh the stale balance would be credited back on refund.
                await self.db.refresh(wallet)
                self.db.add(
                    LedgerTransaction(
                        user_id=user_id,
                        wallet_id=wallet.id,
                        type="bonus_spent",
                        amount_rub=float(bonus),
                        is_bonus=True,
                        reason=f"Частичная оплата проекта {project_id}",
                        reference_id=payment.id,
                    )
                )

            if remaining <= 0:
                # Full bonus payment: no call to YooKassa at all.
                payment.status = "paid"
                payment.paid_at = datetime.now(UTC)
                project.paid_rub = float(price)
                await self.project_repo.update(project)
                await self.db.commit()
                logger.info("Checkout %s paid entirely with bonuses", payment.id)
                return self._response(payment)

            await self.db.commit()
        except IntegrityError:
            # Two concurrent first attempts with the same client key: the
            # loser must resume the winner, not return a 500.
            winner = await self._resolve_checkout_conflict(
                user_id, project_id, payment_key
            )
            if winner is not None:
                return winner
            raise

        # Stable provider key: a timeout retry resumes the same YooKassa payment.
        return await self._submit_to_provider(payment, project_id)

    async def _resolve_checkout_conflict(
        self, user_id: UUID, project_id: UUID, key: str
    ) -> PaymentResponse | None:
        """Return the payment inserted by a concurrent request with the same key."""
        await self.db.rollback()
        winner = await self.db.scalar(
            select(Payment)
            .where(
                Payment.user_id == user_id,
                Payment.project_id == project_id,
                Payment.idempotency_key == key,
            )
            .order_by(Payment.created_at.desc())
        )
        if winner is None:
            return None
        if winner.status == "pending" and not winner.external_payment_id:
            return await self._submit_to_provider(winner, project_id)
        return self._response(winner)

    async def _submit_to_provider(
        self, payment: Payment, project_id: UUID
    ) -> PaymentResponse:
        provider_payment = await self.yookassa.create_payment(
            amount=float(money(payment.amount_rub)),
            currency=payment.currency or "RUB",
            description=f"Поздравление #{project_id}",
            idempotency_key=str(payment.id),
            metadata={"payment_id": str(payment.id), "project_id": str(project_id)},
        )
        payment.external_payment_id = provider_payment.get("id")
        payment.provider_payload = provider_payment
        await self.db.commit()

        response = self._response(payment)
        confirmation = provider_payment.get("confirmation") or {}
        if confirmation.get("confirmation_url"):
            response.confirmation_url = confirmation["confirmation_url"]
        return response

    async def refund(self, payment: Payment, reason: str) -> None:
        """Return the bonus part of a failed/cancelled checkout exactly once."""
        bonus = money(payment.bonus_amount_rub)
        if bonus <= 0:
            return
        existing = await self.db.scalar(
            select(LedgerTransaction).where(
                LedgerTransaction.reference_id == payment.id,
                LedgerTransaction.type == "bonus_refund",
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
        else:
            await self.db.refresh(wallet)
        wallet.bonus_balance = float(money(wallet.bonus_balance) + bonus)
        self.db.add(
            LedgerTransaction(
                user_id=payment.user_id,
                wallet_id=wallet.id,
                type="bonus_refund",
                amount_rub=float(bonus),
                is_bonus=True,
                reason=reason,
                reference_id=payment.id,
            )
        )
