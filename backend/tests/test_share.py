"""Public share delivery: no account, safe password handling, fresh links."""

import hashlib
from uuid import uuid4

import pytest

from app.core.config import settings
from app.models.delivery import DeliveryLink
from app.models.generation import Generation
from app.models.project import Project


class FakeStorage:
    async def generate_presigned_url(self, bucket, object_key, expires_in=900, method="GET"):
        return f"https://signed.example.com/{object_key}?expires={expires_in}"


@pytest.fixture
def fake_storage(monkeypatch):
    monkeypatch.setattr("app.workers.utils.get_storage_provider", lambda: FakeStorage())


@pytest.fixture
async def protected_link(db_session, test_user):
    token = uuid4().hex
    project = Project(
        owner_user_id=test_user.id,
        title="Share test",
        status="draft",
        price_rub=0,
    )
    db_session.add(project)
    await db_session.flush()
    generation = Generation(
        project_id=project.id,
        type="final",
        status="completed",
        output_json={
            "video_object_key": f"outputs/{project.id}/final.mp4",
            "bucket": settings.MINIO_BUCKET,
            "duration_sec": 6,
            "width": 720,
            "height": 1280,
        },
    )
    db_session.add(generation)
    await db_session.flush()
    link = DeliveryLink(
        project_id=project.id,
        generation_id=generation.id,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        password_hash=hashlib.sha256(b"correct-horse").hexdigest(),
        is_active=True,
    )
    db_session.add(link)
    await db_session.commit()
    await db_session.refresh(link)
    return token, link


@pytest.mark.asyncio
async def test_protected_embed_renders_password_form_without_secret_in_url(
    client, protected_link
):
    token, _ = protected_link
    response = await client.get(f"/api/v1/share/{token}/embed")

    assert response.status_code == 200
    assert "password protected" in response.text.lower()
    assert "/access" in response.text
    assert "correct-horse" not in response.text
    assert "?password=" not in response.text


@pytest.mark.asyncio
async def test_access_with_password_refreshes_url_and_counts_one_view(
    client, db_session, protected_link, fake_storage
):
    token, link = protected_link
    response = await client.post(
        f"/api/v1/share/{token}/access",
        json={"password": "correct-horse"},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["password_required"] is False
    assert body["video_url"].startswith("https://signed.example.com/")
    assert body["width"] == 720

    await db_session.refresh(link)
    assert link.view_count == 1


@pytest.mark.asyncio
async def test_wrong_password_does_not_unlock(client, protected_link, fake_storage):
    token, _ = protected_link
    response = await client.post(
        f"/api/v1/share/{token}/access",
        json={"password": "wrong"},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert response.status_code in (400, 403, 422)


@pytest.mark.asyncio
async def test_unprotected_embed_includes_fresh_signed_video_url(
    client, db_session, protected_link, fake_storage
):
    token, link = protected_link
    link.password_hash = None
    await db_session.commit()

    response = await client.get(f"/api/v1/share/{token}/embed")

    assert response.status_code == 200
    assert 'property="og:video"' in response.text
    assert "https://signed.example.com/" in response.text
    assert "correct-horse" not in response.text
