"""Repository documentation and deployment config checks."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_readme_is_utf8():
    raw = (ROOT / "README.md").read_bytes()
    assert not raw.startswith((b"\xff\xfe", b"\xfe\xff"))
    assert b"\x00" not in raw
    text = raw.decode("utf-8")
    assert "Дарагент" in text


def test_infra_ports_bound_to_loopback():
    import yaml

    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = ["postgres", "redis", "minio", "prometheus", "grafana", "cadvisor"]
    for name in services:
        ports = compose["services"][name].get("ports", [])
        assert ports, name
        for port in ports:
            assert str(port).startswith("127.0.0.1:"), (name, port)


def test_compose_requires_passwords():
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for var in (
        "POSTGRES_PASSWORD",
        "REDIS_PASSWORD",
        "MINIO_SECRET_KEY",
        "GRAFANA_ADMIN_PASSWORD",
    ):
        assert "${" + var + ":?" in text, var
        assert "${" + var + ":-" not in text, var


def test_env_example_lists_required_passwords():
    text = (ROOT / "backend/.env.example").read_text(encoding="utf-8")
    for var in (
        "POSTGRES_PASSWORD",
        "REDIS_PASSWORD",
        "MINIO_SECRET_KEY",
        "GRAFANA_ADMIN_PASSWORD",
    ):
        assert var + "=" in text, var


def test_readme_documents_loopback_and_required_passwords():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "127.0.0.1" in text
    for var in (
        "POSTGRES_PASSWORD",
        "REDIS_PASSWORD",
        "MINIO_SECRET_KEY",
        "GRAFANA_ADMIN_PASSWORD",
    ):
        assert var in text, var


def test_gallery_status_column_matches_migration():
    """Migration 026 creates VARCHAR(20), not a native PostgreSQL ENUM."""
    import sqlalchemy as sa

    from app.models.gallery import GallerySubmission

    column = GallerySubmission.__table__.c.status
    assert isinstance(column.type, sa.String)
    assert column.type.length == 20


async def test_public_gallery_endpoint(client):
    response = await client.get("/api/v1/gallery/public")
    assert response.status_code == 200
    assert response.json() == {"items": []}
