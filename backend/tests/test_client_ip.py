"""Client IP resolution behind trusted proxies."""

import pytest
from starlette.requests import Request

from app.core.config import settings
from app.core.dependencies import get_client_ip


def _request(peer: str, forwarded_for: str | None = None) -> Request:
    headers = []
    if forwarded_for is not None:
        headers.append((b"x-forwarded-for", forwarded_for.encode()))
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/payments/webhook/yookassa",
            "headers": headers,
            "client": (peer, 12345),
            "server": ("test", 80),
            "scheme": "http",
            "query_string": b"",
        }
    )


def test_xff_is_ignored_from_untrusted_peer(monkeypatch):
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", "10.0.0.0/8")
    request = _request("203.0.113.5", "185.71.76.10")
    assert get_client_ip(request) == "203.0.113.5"


def test_xff_from_trusted_proxy_uses_rightmost_untrusted(monkeypatch):
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", "10.0.0.0/8")
    request = _request("10.0.0.2", "185.71.76.10, 198.51.100.7")
    assert get_client_ip(request) == "198.51.100.7"


def test_xff_skips_multiple_trusted_proxies(monkeypatch):
    monkeypatch.setattr(
        settings, "TRUSTED_PROXY_IPS", "10.0.0.0/8,192.168.0.0/16"
    )
    request = _request(
        "10.0.0.2", "192.168.1.5, 203.0.113.9, 10.1.2.3"
    )
    assert get_client_ip(request) == "203.0.113.9"


@pytest.mark.asyncio
async def test_webhook_uses_shared_trusted_proxy_ip(client, monkeypatch):
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", "127.0.0.0/8")
    response = await client.post(
        "/api/v1/payments/webhook/yookassa",
        json={
            "event": "payment.succeeded",
            "object": {"id": "ext-untrusted", "status": "succeeded"},
        },
        headers={
            "X-Forwarded-For": "185.71.76.10, 203.0.113.9",
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    assert response.status_code == 422
