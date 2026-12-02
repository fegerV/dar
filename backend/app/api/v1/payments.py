import ipaddress
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.schemas.payment import (
    EntitlementResponse,
    PaymentCreate,
    PaymentResponse,
    PaymentWebhookResponse,
    WalletResponse,
)
from app.services.entitlements.service import EntitlementService
from app.services.payments.checkout import CheckoutService
from app.services.payments.service import PaymentService

router = APIRouter(prefix="/payments", tags=["Payments"])


@router.get("/wallet", response_model=WalletResponse)
async def get_wallet(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    service = PaymentService(db)
    return await service.wallet_service.get_wallet(current_user.id)


@router.post("/projects/{project_id}", response_model=PaymentResponse)
async def create_payment(
    project_id: UUID,
    body: PaymentCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    # All checkout rules (bonus debit, Decimal amounts, idempotency, provider
    # call) live in one service; the route only transports the request.
    service = CheckoutService(db)
    return await service.checkout(
        current_user.id, project_id, body, idempotency_key=idempotency_key
    )


@router.get("/{payment_id}", response_model=PaymentResponse)
async def get_payment(
    payment_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    service = PaymentService(db)
    return await service.get_payment(payment_id, current_user.id)


def _trusted_client_ip(request: Request) -> str | None:
    """Only honour X-Forwarded-For when the peer is a configured proxy."""
    peer = request.client.host if request.client else None
    forwarded = request.headers.get("X-Forwarded-For")
    if not forwarded or not peer:
        return peer
    networks = []
    for chunk in settings.TRUSTED_PROXY_IPS.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            networks.append(ipaddress.ip_network(chunk, strict=False))
        except ValueError:
            continue
    if not networks:
        return peer
    try:
        if not any(ipaddress.ip_address(peer) in net for net in networks):
            return peer
    except ValueError:
        return peer
    return forwarded.split(",")[0].strip() or peer


@router.post("/webhook/yookassa", response_model=PaymentWebhookResponse)
async def yookassa_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    raw_body = await request.body()
    body = await request.json()
    signature = request.headers.get("X-Yookassa-Signature")

    service = PaymentService(db)
    result = await service.handle_webhook(
        raw_body, body, signature, _trusted_client_ip(request)
    )
    return PaymentWebhookResponse(**result)


@router.get("/entitlements", response_model=list[EntitlementResponse])
async def list_entitlements(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    service = EntitlementService(db)
    return await service.list_entitlements(current_user.id)


@router.post("/entitlements/{entitlement_id}/consume", response_model=EntitlementResponse)
async def consume_entitlement(
    entitlement_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    service = EntitlementService(db)
    return await service.consume_entitlement(current_user.id, entitlement_id)
