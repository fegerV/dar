"""Checkout consistency and YooKassa notification regression tests."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.exceptions import ValidationException
from app.models.payment import LedgerTransaction, Payment, Wallet
from app.models.project import Project
from app.schemas.payment import PaymentCreate
from app.services.payments.checkout import CheckoutService
from app.services.payments.service import PaymentService


async def _project(db_session, test_user, price=590.0):
    project = Project(
        owner_user_id=test_user.id, title="Checkout", status="brief_completed", price_rub=price
    )
    db_session.add(project)
    await db_session.commit()
    await db_session.refresh(project)
    return project


async def _wallet(db_session, test_user, bonus=0.0, balance=0.0):
    wallet = Wallet(user_id=test_user.id, bonus_balance=bonus, balance_rub=balance)
    db_session.add(wallet)
    await db_session.commit()
    await db_session.refresh(wallet)
    return wallet


@pytest.mark.asyncio
async def test_full_bonus_checkout_skips_yookassa(db_session, test_user, monkeypatch):
    project = await _project(db_session, test_user)
    wallet = await _wallet(db_session, test_user, bonus=590.0)
    service = CheckoutService(db_session)
    service.yookassa.create_payment = AsyncMock()

    response = await service.checkout(
        test_user.id,
        project.id,
        PaymentCreate(method="bonus", idempotency_key="checkout-1"),
    )

    assert response.status == "paid"
    assert response.amount_rub == 0.0
    service.yookassa.create_payment.assert_not_awaited()
    await db_session.refresh(wallet)
    await db_session.refresh(project)
    assert float(wallet.bonus_balance) == 0.0
    assert float(project.paid_rub) == 590.0
    ledger = (await db_session.execute(select(LedgerTransaction))).scalars().all()
    assert any(tx.type == "bonus_spent" for tx in ledger)


@pytest.mark.asyncio
async def test_partial_bonus_retry_does_not_double_debit(db_session, test_user):
    project = await _project(db_session, test_user)
    wallet = await _wallet(db_session, test_user, bonus=100.0)
    service = CheckoutService(db_session)
    service.yookassa.create_payment = AsyncMock(
        return_value={
            "id": "ext-1",
            "status": "pending",
            "confirmation": {"confirmation_url": "https://yookassa.test/pay"},
        }
    )
    body = PaymentCreate(method="bank_card", idempotency_key="checkout-2")

    first = await service.checkout(test_user.id, project.id, body)
    second = await service.checkout(test_user.id, project.id, body)

    assert first.id == second.id
    assert first.amount_rub == 490.0
    assert first.bonus_amount_rub == 100.0
    assert second.confirmation_url == "https://yookassa.test/pay"
    service.yookassa.create_payment.assert_awaited_once()
    await db_session.refresh(wallet)
    assert float(wallet.bonus_balance) == 0.0
    assert float(wallet.balance_rub) == 0.0
    payments = (
        await db_session.execute(select(Payment).where(Payment.project_id == project.id))
    ).scalars().all()
    assert len(payments) == 1


@pytest.mark.asyncio
async def test_completed_payment_marks_project_paid(db_session, test_user):
    project = await _project(db_session, test_user, price=490.0)
    await _wallet(db_session, test_user, bonus=490.0)
    checkout = CheckoutService(db_session)
    payment_response = await checkout.checkout(
        test_user.id, project.id, PaymentCreate(method="bonus", idempotency_key="checkout-3")
    )
    payment = await db_session.get(Payment, payment_response.id)
    payment.external_payment_id = "ext-3"
    payment.currency = "RUB"
    await db_session.commit()

    service = PaymentService(db_session)
    service.yookassa.get_payment = AsyncMock(
        return_value={
            "id": "ext-3",
            "status": "succeeded",
            "amount": {"value": "0.00", "currency": "RUB"},
        }
    )
    result = await service.handle_webhook(
        b"{}",
        {
            "event": "payment.succeeded",
            "metadata": {"payment_id": str(payment.id)},
            "object": {"id": "ext-3", "status": "succeeded"},
        },
        client_ip="185.71.76.10",
    )
    assert result["status"] == "already_processed" or result["status"] == "paid"
    await db_session.refresh(project)
    assert float(project.paid_rub) == 490.0


@pytest.mark.asyncio
async def test_stale_webhook_cannot_rollback_paid(db_session, test_user):
    project = await _project(db_session, test_user)
    await _wallet(db_session, test_user)
    payment = Payment(
        user_id=test_user.id,
        project_id=project.id,
        provider_id=uuid4(),
        status="paid",
        method="bank_card",
        currency="RUB",
        amount_rub=590.0,
        bonus_amount_rub=0,
        discount_rub=0,
        external_payment_id="ext-4",
        provider_payload={},
    )
    db_session.add(payment)
    await db_session.commit()

    service = PaymentService(db_session)
    service.yookassa.get_payment = AsyncMock(
        return_value={
            "id": "ext-4",
            "status": "canceled",
            "amount": {"value": "590.00", "currency": "RUB"},
        }
    )
    result = await service.handle_webhook(
        b"{}",
        {
            "event": "payment.canceled",
            "object": {"id": "ext-4", "status": "canceled"},
        },
        client_ip="185.71.76.10",
    )
    await db_session.refresh(payment)
    assert payment.status == "paid"
    assert result["status"] == "already_processed"


@pytest.mark.asyncio
async def test_cancel_refunds_bonus_once(db_session, test_user):
    project = await _project(db_session, test_user, price=590.0)
    wallet = await _wallet(db_session, test_user, bonus=100.0)
    service = CheckoutService(db_session)
    service.yookassa.create_payment = AsyncMock(return_value={"id": "ext-5", "status": "pending"})
    response = await service.checkout(
        test_user.id, project.id, PaymentCreate(method="bank_card", idempotency_key="checkout-5")
    )
    payment = await db_session.get(Payment, response.id)
    payment.external_payment_id = "ext-5"
    await db_session.commit()

    payments = PaymentService(db_session)
    payments.yookassa.get_payment = AsyncMock(
        return_value={
            "id": "ext-5",
            "status": "canceled",
            "amount": {"value": "490.00", "currency": "RUB"},
        }
    )
    for _ in range(2):
        await payments.handle_webhook(
            b"{}",
            {
                "event": "payment.canceled",
                "object": {"id": "ext-5", "status": "canceled"},
            },
            client_ip="185.71.76.10",
        )
    await db_session.refresh(wallet)
    assert float(wallet.bonus_balance) == 100.0
    refunds = (
        await db_session.execute(
            select(LedgerTransaction).where(LedgerTransaction.type == "bonus_refund")
        )
    ).scalars().all()
    assert len(refunds) == 1


@pytest.mark.asyncio
async def test_webhook_amount_mismatch_is_rejected(db_session, test_user):
    await _project(db_session, test_user)
    await _wallet(db_session, test_user)
    payment = Payment(
        user_id=test_user.id,
        provider_id=uuid4(),
        status="pending",
        method="bank_card",
        currency="RUB",
        amount_rub=590.0,
        bonus_amount_rub=0,
        discount_rub=0,
        external_payment_id="ext-6",
        provider_payload={},
    )
    db_session.add(payment)
    await db_session.commit()
    service = PaymentService(db_session)
    service.yookassa.get_payment = AsyncMock(
        return_value={
            "id": "ext-6",
            "status": "succeeded",
            "amount": {"value": "1.00", "currency": "RUB"},
        }
    )
    with pytest.raises(ValidationException, match="does not match"):
        await service.handle_webhook(
            b"{}",
            {
                "event": "payment.succeeded",
                "object": {"id": "ext-6", "status": "succeeded"},
            },
            client_ip="185.71.76.10",
        )
    await db_session.refresh(payment)
    assert payment.status == "pending"


@pytest.mark.asyncio
async def test_partial_bonus_webhook_verifies_amount_rub(db_session, test_user):
    """YooKassa is charged only amount_rub; bonus part must not be added."""
    project = await _project(db_session, test_user, price=590.0)
    await _wallet(db_session, test_user, bonus=100.0)
    checkout = CheckoutService(db_session)
    checkout.yookassa.create_payment = AsyncMock(
        return_value={
            "id": "ext-partial",
            "status": "pending",
            "confirmation": {"confirmation_url": "https://yookassa.test/pay"},
        }
    )
    response = await checkout.checkout(
        test_user.id,
        project.id,
        PaymentCreate(method="bank_card", idempotency_key="checkout-partial"),
    )
    assert response.amount_rub == 490.0
    assert response.bonus_amount_rub == 100.0

    service = PaymentService(db_session)
    service.yookassa.get_payment = AsyncMock(
        return_value={
            "id": "ext-partial",
            "status": "succeeded",
            "amount": {"value": "490.00", "currency": "RUB"},
        }
    )
    result = await service.handle_webhook(
        b"{}",
        {
            "event": "payment.succeeded",
            "metadata": {"payment_id": str(response.id)},
            "object": {"id": "ext-partial", "status": "succeeded"},
        },
        client_ip="185.71.76.10",
    )
    payment = await db_session.get(Payment, response.id)
    await db_session.refresh(project)
    assert result["status"] == "paid"
    assert payment.status == "paid"
    assert float(project.paid_rub) == 590.0


@pytest.mark.asyncio
async def test_failed_checkout_retry_creates_new_payment_and_redebits_bonus(
    db_session, test_user
):
    project = await _project(db_session, test_user, price=590.0)
    wallet = await _wallet(db_session, test_user, bonus=100.0)
    checkout = CheckoutService(db_session)
    checkout.yookassa.create_payment = AsyncMock(
        side_effect=[
            {
                "id": "ext-r1",
                "status": "pending",
                "confirmation": {"confirmation_url": "https://yookassa.test/1"},
            },
            {
                "id": "ext-r2",
                "status": "pending",
                "confirmation": {"confirmation_url": "https://yookassa.test/2"},
            },
        ]
    )
    body = PaymentCreate(method="bank_card", idempotency_key="retry-key")
    first = await checkout.checkout(test_user.id, project.id, body)
    await db_session.refresh(wallet)
    assert float(wallet.bonus_balance) == 0.0

    payments = PaymentService(db_session)
    payments.yookassa.get_payment = AsyncMock(
        side_effect=lambda remote_id: {
            "id": remote_id,
            "status": "canceled",
            "amount": {"value": "490.00", "currency": "RUB"},
        }
    )
    await payments.handle_webhook(
        b"{}",
        {
            "event": "payment.canceled",
            "metadata": {"payment_id": str(first.id)},
            "object": {"id": "ext-r1", "status": "canceled"},
        },
        client_ip="185.71.76.10",
    )
    await db_session.refresh(wallet)
    assert float(wallet.bonus_balance) == 100.0
    first_row = await db_session.get(Payment, first.id)
    assert first_row.status == "failed"

    second = await checkout.checkout(test_user.id, project.id, body)
    assert second.id != first.id
    assert second.status == "pending"
    assert second.amount_rub == 490.0
    assert second.bonus_amount_rub == 100.0
    second_row = await db_session.get(Payment, second.id)
    assert second_row.idempotency_key != first_row.idempotency_key
    await db_session.refresh(wallet)
    assert float(wallet.bonus_balance) == 0.0
    assert checkout.yookassa.create_payment.await_count == 2
    second_call = checkout.yookassa.create_payment.await_args_list[1]
    assert second_call.kwargs["idempotency_key"] == str(second.id)
    assert second_call.kwargs["amount"] == 490.0

    third = await checkout.checkout(test_user.id, project.id, body)
    assert third.id == second.id
    rows = (
        await db_session.execute(select(Payment).where(Payment.project_id == project.id))
    ).scalars().all()
    assert len(rows) == 2
    assert checkout.yookassa.create_payment.await_count == 2
    await db_session.refresh(wallet)
    assert float(wallet.bonus_balance) == 0.0

    for _ in range(2):
        await payments.handle_webhook(
            b"{}",
            {
                "event": "payment.canceled",
                "metadata": {"payment_id": str(second.id)},
                "object": {"id": "ext-r2", "status": "canceled"},
            },
            client_ip="185.71.76.10",
        )
    await db_session.refresh(wallet)
    assert float(wallet.bonus_balance) == 100.0
    refunds = (
        await db_session.execute(
            select(LedgerTransaction).where(
                LedgerTransaction.type == "bonus_refund",
                LedgerTransaction.reference_id == second.id,
            )
        )
    ).scalars().all()
    assert len(refunds) == 1


@pytest.mark.asyncio
async def test_webhook_uses_provider_status_not_body_event(db_session, test_user):
    project = await _project(db_session, test_user)
    await _wallet(db_session, test_user)
    payment = Payment(
        user_id=test_user.id,
        project_id=project.id,
        provider_id=uuid4(),
        status="pending",
        method="bank_card",
        currency="RUB",
        amount_rub=590.0,
        bonus_amount_rub=0,
        discount_rub=0,
        external_payment_id="ext-event-only",
        provider_payload={},
    )
    db_session.add(payment)
    await db_session.commit()

    service = PaymentService(db_session)
    service.yookassa.get_payment = AsyncMock(
        return_value={
            "id": "ext-event-only",
            "status": "pending",
            "amount": {"value": "590.00", "currency": "RUB"},
        }
    )
    result = await service.handle_webhook(
        b"{}",
        {
            "event": "payment.succeeded",
            "object": {"id": "ext-event-only", "status": "succeeded"},
        },
        client_ip="185.71.76.10",
    )
    await db_session.refresh(payment)
    assert payment.status == "pending"
    assert result["status"] != "paid"


@pytest.mark.asyncio
async def test_project_payment_does_not_credit_wallet_and_replay_is_noop(
    db_session, test_user
):
    project = await _project(db_session, test_user, price=590.0)
    wallet = await _wallet(db_session, test_user)
    payment = Payment(
        user_id=test_user.id,
        project_id=project.id,
        provider_id=uuid4(),
        status="pending",
        method="bank_card",
        currency="RUB",
        amount_rub=590.0,
        bonus_amount_rub=0,
        discount_rub=0,
        external_payment_id="ext-project-credit",
        provider_payload={},
    )
    db_session.add(payment)
    await db_session.commit()

    service = PaymentService(db_session)
    service.yookassa.get_payment = AsyncMock(
        return_value={
            "id": "ext-project-credit",
            "status": "succeeded",
            "amount": {"value": "590.00", "currency": "RUB"},
        }
    )
    body = {
        "event": "payment.succeeded",
        "metadata": {"payment_id": str(payment.id)},
        "object": {"id": "ext-project-credit", "status": "succeeded"},
    }
    await service.handle_webhook(b"{}", body, client_ip="185.71.76.10")
    await db_session.refresh(wallet)
    await db_session.refresh(project)
    assert float(wallet.balance_rub) == 0.0
    assert float(project.paid_rub) == 590.0

    second = await service.handle_webhook(b"{}", body, client_ip="185.71.76.10")
    await db_session.refresh(wallet)
    assert float(wallet.balance_rub) == 0.0
    assert second["status"] == "already_processed"


@pytest.mark.asyncio
async def test_wallet_topup_credited_exactly_once(db_session, test_user):
    wallet = await _wallet(db_session, test_user)
    payment = Payment(
        user_id=test_user.id,
        project_id=None,
        provider_id=uuid4(),
        status="pending",
        method="bank_card",
        currency="RUB",
        amount_rub=590.0,
        bonus_amount_rub=0,
        discount_rub=0,
        external_payment_id="ext-topup-once",
        provider_payload={},
    )
    db_session.add(payment)
    await db_session.commit()

    service = PaymentService(db_session)
    service.yookassa.get_payment = AsyncMock(
        return_value={
            "id": "ext-topup-once",
            "status": "succeeded",
            "amount": {"value": "590.00", "currency": "RUB"},
        }
    )
    body = {
        "event": "payment.succeeded",
        "metadata": {"payment_id": str(payment.id)},
        "object": {"id": "ext-topup-once", "status": "succeeded"},
    }
    await service.handle_webhook(b"{}", body, client_ip="185.71.76.10")
    await service.handle_webhook(b"{}", body, client_ip="185.71.76.10")
    await db_session.refresh(wallet)
    assert float(wallet.balance_rub) == 590.0
    ledger = (
        await db_session.execute(
            select(LedgerTransaction).where(
                LedgerTransaction.reference_id == payment.id,
                LedgerTransaction.type == "payment",
            )
        )
    ).scalars().all()
    assert len(ledger) == 1


@pytest.mark.asyncio
async def test_webhook_does_not_commit_before_transaction_end(
    db_session, test_user, monkeypatch
):
    wallet = await _wallet(db_session, test_user)
    payment = Payment(
        user_id=test_user.id,
        project_id=None,
        provider_id=uuid4(),
        status="pending",
        method="bank_card",
        currency="RUB",
        amount_rub=590.0,
        bonus_amount_rub=0,
        discount_rub=0,
        external_payment_id="ext-atomic",
        provider_payload={},
    )
    db_session.add(payment)
    await db_session.commit()

    from app.services.referrals.service import ReferralService

    async def fail_after_credit(self, user_id):
        raise RuntimeError("boom")

    monkeypatch.setattr(
        ReferralService, "mark_referral_completed", fail_after_credit
    )
    service = PaymentService(db_session)
    service.yookassa.get_payment = AsyncMock(
        return_value={
            "id": "ext-atomic",
            "status": "succeeded",
            "amount": {"value": "590.00", "currency": "RUB"},
        }
    )
    with pytest.raises(RuntimeError, match="boom"):
        await service.handle_webhook(
            b"{}",
            {
                "event": "payment.succeeded",
                "metadata": {"payment_id": str(payment.id)},
                "object": {"id": "ext-atomic", "status": "succeeded"},
            },
            client_ip="185.71.76.10",
        )
    await db_session.rollback()
    await db_session.refresh(wallet)
    await db_session.refresh(payment)
    assert float(wallet.balance_rub) == 0.0
    assert payment.status == "pending"


@pytest.mark.asyncio
async def test_pending_without_external_id_retries_provider_with_same_key(
    db_session, test_user
):
    project = await _project(db_session, test_user, price=590.0)
    wallet = await _wallet(db_session, test_user, bonus=100.0)
    checkout = CheckoutService(db_session)
    checkout.yookassa.create_payment = AsyncMock(
        side_effect=[
            RuntimeError("provider timeout"),
            {
                "id": "ext-retry-ok",
                "status": "pending",
                "confirmation": {"confirmation_url": "https://yookassa.test/retry"},
            },
        ]
    )
    body = PaymentCreate(method="bank_card", idempotency_key="pending-retry")
    with pytest.raises(RuntimeError, match="provider timeout"):
        await checkout.checkout(test_user.id, project.id, body)

    rows = (
        await db_session.execute(select(Payment).where(Payment.project_id == project.id))
    ).scalars().all()
    assert len(rows) == 1
    payment_id = rows[0].id
    assert rows[0].status == "pending"
    assert rows[0].external_payment_id is None

    response = await checkout.checkout(test_user.id, project.id, body)
    assert response.id == payment_id
    assert response.confirmation_url == "https://yookassa.test/retry"
    assert checkout.yookassa.create_payment.await_count == 2
    first_call = checkout.yookassa.create_payment.await_args_list[0]
    second_call = checkout.yookassa.create_payment.await_args_list[1]
    assert second_call.kwargs["idempotency_key"] == str(payment_id)
    assert second_call.kwargs["idempotency_key"] == first_call.kwargs["idempotency_key"]
    assert second_call.kwargs["amount"] == 490.0
    rows = (
        await db_session.execute(select(Payment).where(Payment.project_id == project.id))
    ).scalars().all()
    assert len(rows) == 1
    await db_session.refresh(wallet)
    assert float(wallet.bonus_balance) == 0.0


@pytest.mark.asyncio
async def test_concurrent_checkout_integrity_error_returns_winner(
    db_session, test_user, monkeypatch
):
    from sqlalchemy.exc import IntegrityError

    project = await _project(db_session, test_user, price=590.0)
    wallet = await _wallet(db_session, test_user, bonus=100.0)
    body = PaymentCreate(method="bank_card", idempotency_key="race-key")

    service = CheckoutService(db_session)
    service.yookassa.create_payment = AsyncMock(
        return_value={
            "id": "ext-winner",
            "status": "pending",
            "confirmation": {"confirmation_url": "https://yookassa.test/win"},
        }
    )
    winner_response = await service.checkout(test_user.id, project.id, body)
    await db_session.refresh(wallet)
    assert float(wallet.bonus_balance) == 0.0

    original_attempt_no = CheckoutService._attempt_no
    first_lookup = True

    def hide_on_first_lookup(payment, base_key):
        nonlocal first_lookup
        if first_lookup:
            first_lookup = False
            return 0
        return original_attempt_no(payment, base_key)

    monkeypatch.setattr(CheckoutService, "_attempt_no", staticmethod(hide_on_first_lookup))

    # Before the fix this raises IntegrityError instead of returning the
    # competing payment (a 500 to the second concurrent client).
    response = await service.checkout(test_user.id, project.id, body)
    assert response.id == winner_response.id
    assert response.confirmation_url == "https://yookassa.test/win"
    service.yookassa.create_payment.assert_awaited_once()
    await db_session.refresh(wallet)
    assert float(wallet.bonus_balance) == 0.0
    rows = (
        await db_session.execute(
            select(Payment).where(Payment.project_id == winner_response.project_id)
        )
    ).scalars().all()
    assert len(rows) == 1
