import html
import json
from urllib.parse import quote, urlparse

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import ValidationException
from app.schemas.delivery import PublicShareAccessRequest, PublicShareView
from app.services.delivery.service import DeliveryService
from app.services.referrals.service import ReferralService

router = APIRouter(prefix="/share", tags=["Public Share"])


def _safe_url(value: str | None) -> str:
    """Only http(s) URLs may be injected into HTML or Open Graph tags."""
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return value


def _escape(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _json_for_script(value: object) -> str:
    """Serialize JSON safely for embedding inside an HTML <script> tag."""
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def _password_form_html(token: str) -> str:
    """Public gate for a protected link; the password stays in the POST body."""
    token_json = _json_for_script(token)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Daragent — protected greeting</title>
</head>
<body>
    <div id="gate">
        <h1>This greeting is password protected</h1>
        <form onsubmit="unlock(event)">
            <input id="share-password" type="password" autocomplete="current-password" required>
            <button type="submit">Open greeting</button>
        </form>
        <p id="password-error" role="alert"></p>
    </div>
    <script>
    const TOKEN = {token_json};
    async function unlock(event) {{
        event.preventDefault();
        const password = document.getElementById("share-password").value;
        const error = document.getElementById("password-error");
        error.textContent = "";
        try {{
            const cookieMatch = document.cookie.match(/(?:^|; )csrf_token=([^;]*)/);
            const csrfToken = cookieMatch ? decodeURIComponent(cookieMatch[1]) : "";
            const response = await fetch(`/api/v1/share/${{encodeURIComponent(TOKEN)}}/access`, {{
                method: "POST",
                headers: {{
                    "Content-Type": "application/json",
                    "X-CSRF-Token": csrfToken,
                    "X-Requested-With": "XMLHttpRequest",
                }},
                credentials: "same-origin",
                body: JSON.stringify({{password}}),
            }});
            if (!response.ok) throw new Error("Invalid password or expired link");
            const data = await response.json();
            const videoUrl = new URL(data.video_url || "", window.location.href);
            if (!["http:", "https:"].includes(videoUrl.protocol)) {{
                throw new Error("Invalid video URL");
            }}
            const video = document.createElement("video");
            video.controls = true;
            video.playsInline = true;
            video.preload = "metadata";
            video.src = videoUrl.href;
            if (data.thumbnail_url) {{
                const poster = new URL(data.thumbnail_url, window.location.href);
                if (["http:", "https:"].includes(poster.protocol)) video.poster = poster.href;
            }}
            document.getElementById("gate").remove();
            document.body.appendChild(video);
        }} catch (err) {{
            error.textContent = err instanceof Error ? err.message : "Could not open the greeting";
        }}
    }}
    </script>
</body>
</html>"""


@router.get("/{token}", response_model=PublicShareView)
async def get_public_share(
    token: str,
    ref: str | None = Query(default=None, description="Referral code for attribution"),
    db: AsyncSession = Depends(get_db),
):
    if ref:
        ref_service = ReferralService(db)
        code_obj = await ref_service.repo.get_by_code(ref)
        if code_obj:
            await DeliveryService(db).repo.track_referral_view_by_code(token, ref)
        else:
            raise ValidationException("Invalid referral code")

    service = DeliveryService(db)
    return await service.get_public_share(token)


@router.post("/{token}/access", response_model=PublicShareView)
async def access_protected_share(
    token: str,
    body: PublicShareAccessRequest,
    db: AsyncSession = Depends(get_db),
):
    """Submit a link password in the request body, never in the URL."""
    return await DeliveryService(db).get_public_share(token, body.password)


@router.get("/{token}/embed", response_class=HTMLResponse)
async def get_share_embed(
    token: str,
    request: Request,
    ref: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    """HTML page with Open Graph and Twitter Card metadata for social sharing."""
    service = DeliveryService(db)
    view = await service.get_public_share(token, allow_password_required=True)
    if view.password_required:
        return HTMLResponse(content=_password_form_html(token), status_code=200)

    base_url = str(request.base_url).rstrip("/") if request else ""
    share_url = f"{base_url}/share/{quote(token, safe='')}"
    if ref:
        share_url += f"?ref={quote(ref, safe='')}"

    title = _escape(view.title or "Daragent — AI-generated video greeting")
    description = _escape(f"Watch this personal video greeting. Duration: {view.duration_sec or 0}s")
    image_url = _escape(_safe_url(view.thumbnail_url) or f"{base_url}/static/daragent_preview.png")
    video_url = _escape(_safe_url(view.video_url))
    og_url = _escape(_safe_url(share_url))
    width = view.width or 1280
    height = view.height or 720

    # Escape every interpolation and serialise data with JSON (not f-string
    # string building) to avoid attribute/script injection from shared titles.
    payload = _json_for_script(view.model_dump(mode="json"))

    html_document = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{title}</title>
    <meta name="description" content="{description}">
    <meta property="og:title" content="{title}">
    <meta property="og:description" content="{description}">
    <meta property="og:image" content="{image_url}">
    <meta property="og:url" content="{og_url}">
    <meta property="og:type" content="video.movie">
    <meta property="og:video" content="{video_url}">
    <meta property="og:video:width" content="{width}">
    <meta property="og:video:height" content="{height}">
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="{title}">
    <meta name="twitter:description" content="{description}">
    <meta name="twitter:image" content="{image_url}">
</head>
<body>
    <video controls playsinline preload="metadata" poster="{image_url}" src="{video_url}"></video>
    <script>window.SHARE_DATA = JSON.parse({json.dumps(payload, ensure_ascii=False)});</script>
</body>
</html>"""
    return HTMLResponse(content=html_document, status_code=200)


@router.get("/{token}/share-links")
async def get_share_links(
    token: str,
    request: Request,
    ref: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Return pre-built share URLs for social platforms."""
    base_url = str(request.base_url).rstrip("/") if request else ""
    share_url = f"{base_url}/share/{quote(token, safe='')}"
    if ref:
        share_url += f"?ref={quote(ref, safe='')}"

    service = DeliveryService(db)
    view = await service.get_public_share(token, track=False)

    title = view.title or "Check out this AI-generated video!"
    text = "A personal video greeting from Daragent"

    encoded_url = quote(share_url, safe="")
    encoded_title = quote(title, safe="")
    encoded_text = quote(text, safe="")

    links = {
        "telegram": f"https://t.me/share/url?url={encoded_url}&text={encoded_text}",
        "twitter": f"https://twitter.com/intent/tweet?text={encoded_text}&url={encoded_url}",
        "facebook": f"https://www.facebook.com/sharer/sharer.php?u={encoded_url}",
        "whatsapp": f"https://api.whatsapp.com/send?text={encoded_text}%20{encoded_url}",
        "vk": f"https://vk.com/share.php?url={encoded_url}&text={encoded_title}",
        "direct": share_url,
    }

    return JSONResponse(content={"links": links, "video_url": view.video_url})
