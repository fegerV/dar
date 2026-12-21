import ipaddress
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import ForbiddenException, UnauthorizedException
from app.core.security import decode_token_async
from app.repositories.users import UserRepository

bearer_scheme = HTTPBearer()


def _trusted_proxy_networks() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for chunk in settings.TRUSTED_PROXY_IPS.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            networks.append(ipaddress.ip_network(chunk, strict=False))
        except ValueError:
            continue
    return networks


def _is_trusted_proxy(
    addr: str, networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network]
) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return any(ip in network for network in networks)


def get_client_ip(request: Request) -> str | None:
    """Resolve the caller IP, trusting X-Forwarded-For only from proxies.

    The chain is walked from right to left, skipping configured trusted proxy
    addresses; the first untrusted address is the real client.
    """
    peer = request.client.host if request.client else None
    forwarded_for = request.headers.get("X-Forwarded-For")
    if not forwarded_for or not peer:
        return peer
    networks = _trusted_proxy_networks()
    if not networks or not _is_trusted_proxy(peer, networks):
        return peer
    chain = [part.strip() for part in forwarded_for.split(",") if part.strip()]
    chain.append(peer)
    for addr in reversed(chain):
        if _is_trusted_proxy(addr, networks):
            continue
        return addr
    return chain[0] if chain else peer


async def get_current_user_id(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> UUID:
    payload = await decode_token_async(credentials.credentials)
    # Only end-user access tokens are accepted here; impersonation/refresh
    # tokens must never authenticate regular API routes.
    if payload is None or payload.get("type") != "access":
        raise UnauthorizedException("Invalid or expired token")
    user_id = payload.get("sub")
    if user_id is None:
        raise UnauthorizedException("Invalid token payload")
    return UUID(user_id)


async def get_current_user(
    request: Request,
    user_id: UUID = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    repo = UserRepository(db)
    user = await repo.get_by_id(user_id)
    if user is None or user.status != "active":
        raise UnauthorizedException("User not found or inactive")

    blocked_ips = (user.metadata_ or {}).get("blocked_ips") or []
    if blocked_ips:
        client_ip = get_client_ip(request)
        if client_ip and client_ip in blocked_ips:
            raise ForbiddenException("Access from this IP address is blocked")

    return user


async def get_current_user_optional(request: Request) -> object | None:
    auth = request.headers.get("authorization")
    if not auth or not auth.lower().startswith("bearer "):
        return None
    token = auth.split(" ", 1)[1]
    payload = await decode_token_async(token)
    if payload is None or payload.get("type") != "access":
        return None
    user_id = payload.get("sub")
    if not user_id:
        return None
    try:
        async for db in get_db():
            repo = UserRepository(db)
            user = await repo.get_by_id(UUID(user_id))
            return user
    except Exception:
        return None
    return None
