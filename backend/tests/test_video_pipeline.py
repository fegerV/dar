"""Regression tests for the real Lite video pipeline."""

import struct
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.config import settings
from app.models.generation import Generation, GenerationJob, GenerationStep
from app.models.project import Project
from app.services.generations.video_adapter import (
    InvalidVideoError,
    ProviderNotConfiguredError,
    VideoJobStatus,
    VideoRequest,
    probe_video,
    resolve_video_adapter,
    validate_lite_video,
)
from app.workers.utils import refresh_signed_urls, upload_video_asset


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def valid_mp4(duration_sec: int = 6, tkhd_version: int = 0) -> bytes:
    """A structurally valid MP4 (no ffprobe needed) for unit tests.

    Width/height are placed at the real ISO BMFF tkhd offsets: 76/80 for
    version 0 and 88/92 for version 1.
    """
    ftyp = _box(b"ftyp", b"isom" + struct.pack(">I", 0x200) + b"isomiso2mp41")
    mvhd_payload = bytearray(100)
    struct.pack_into(">I", mvhd_payload, 12, 1000)  # timescale
    struct.pack_into(">I", mvhd_payload, 16, duration_sec * 1000)  # duration
    if tkhd_version == 1:
        tkhd_payload = bytearray(96)
        tkhd_payload[0] = 1
        width_offset = 88
    else:
        tkhd_payload = bytearray(84)
        width_offset = 76
    struct.pack_into(">II", tkhd_payload, width_offset, 720 << 16, 1280 << 16)
    moov = _box(b"moov", _box(b"mvhd", bytes(mvhd_payload)) + _box(b"tkhd", bytes(tkhd_payload)))
    mdat = _box(b"mdat", b"\x00" * 64)
    return ftyp + moov + mdat


class FakeStorage:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    async def upload(self, bucket, object_key, data, content_type=None, metadata=None):
        self.objects[object_key] = data.read() if hasattr(data, "read") else data
        return f"{bucket}/{object_key}"

    async def generate_presigned_url(self, bucket, object_key, expires_in=900, method="GET"):
        return f"https://signed.example.com/{object_key}?expires={expires_in}"

    async def healthcheck(self):
        return True


@pytest.fixture
def fake_storage(monkeypatch):
    storage = FakeStorage()
    monkeypatch.setattr("app.workers.utils.get_storage_provider", lambda: storage)
    return storage


@pytest.mark.asyncio
async def test_placeholder_stub_is_rejected():
    stub = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2mp41"
    with pytest.raises(InvalidVideoError):
        await probe_video(stub)


@pytest.mark.asyncio
async def test_valid_mp4_probe_reads_duration_from_file(monkeypatch):
    monkeypatch.setattr(settings, "FFPROBE_PATH", "")
    probe = await probe_video(valid_mp4())
    assert probe.duration_sec == 6.0
    assert (probe.width, probe.height) == (720, 1280)
    validate_lite_video(probe)


@pytest.mark.asyncio
async def test_structural_probe_reads_version1_tkhd_dimensions(monkeypatch):
    monkeypatch.setattr(settings, "FFPROBE_PATH", "")
    probe = await probe_video(valid_mp4(tkhd_version=1))
    assert (probe.width, probe.height) == (720, 1280)
    validate_lite_video(probe)


@pytest.mark.asyncio
async def test_truncated_version1_mvhd_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "FFPROBE_PATH", "")
    mvhd_payload = bytearray(20)
    mvhd_payload[0] = 1
    struct.pack_into(">I", mvhd_payload, 12, 1000)
    tkhd_payload = bytearray(84)
    struct.pack_into(">II", tkhd_payload, 76, 720 << 16, 1280 << 16)
    moov = _box(b"moov", _box(b"mvhd", bytes(mvhd_payload)) + _box(b"tkhd", bytes(tkhd_payload)))
    data = _box(b"ftyp", b"isom") + moov + _box(b"mdat", b"\x00" * 64)
    with pytest.raises(InvalidVideoError, match="mvhd box is truncated"):
        await probe_video(data)


@pytest.mark.asyncio
async def test_wrong_duration_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "FFPROBE_PATH", "")
    probe = await probe_video(valid_mp4(duration_sec=30))
    with pytest.raises(InvalidVideoError, match="outside the Lite contract"):
        validate_lite_video(probe)


@pytest.mark.asyncio
async def test_upload_stores_real_bytes_and_only_durable_keys(monkeypatch, fake_storage):
    monkeypatch.setattr(settings, "FFPROBE_PATH", "")
    project_id, generation_id = uuid4(), uuid4()
    data = valid_mp4()
    result = await upload_video_asset(project_id, generation_id, data)

    assert result["video_object_key"] == f"outputs/{project_id}/{generation_id}/final.mp4"
    assert result["duration_sec"] == 6.0
    assert "video_url" not in result
    assert fake_storage.objects[result["video_object_key"]] == data


@pytest.mark.asyncio
async def test_signed_urls_are_refreshed_from_object_keys(fake_storage):
    output = {"video_object_key": "outputs/p/g/final.mp4"}
    refreshed = await refresh_signed_urls(output)
    assert refreshed["video_url"].startswith("https://signed.example.com/")
    assert refreshed["signed_url_expires_in"] == settings.STORAGE_SIGNED_URL_TTL_SECONDS
    assert output == {"video_object_key": "outputs/p/g/final.mp4"}


@pytest.mark.asyncio
async def test_start_is_blocked_without_configured_adapter(db_session, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_TEST_VIDEO_ADAPTER", False)
    with pytest.raises(ProviderNotConfiguredError, match="not configured"):
        await resolve_video_adapter(db_session)


@pytest.mark.asyncio
async def test_test_adapter_never_used_in_production(db_session, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_TEST_VIDEO_ADAPTER", True)
    monkeypatch.setattr(settings, "APP_ENV", "production")
    with pytest.raises(ProviderNotConfiguredError):
        await resolve_video_adapter(db_session)


class FakeAdapter:
    name = "fake_video"

    def __init__(self, job: VideoJobStatus):
        self.job = job
        self.cancelled: list[str] = []

    async def start(self, request: VideoRequest):
        return self.job

    async def poll(self, provider_job_id: str):
        return self.job

    async def cancel(self, provider_job_id: str):
        self.cancelled.append(provider_job_id)


async def _make_generation(db_session, test_user):
    project = Project(
        owner_user_id=test_user.id,
        title="test",
        status="draft",
        price_rub=0,
    )
    db_session.add(project)
    await db_session.flush()
    generation = Generation(
        project_id=project.id,
        type="final",
        status="queued",
        input_json={"approved_script": "С днём рождения!"},
    )
    db_session.add(generation)
    await db_session.flush()
    for no, code in enumerate(("script", "video", "preview"), start=1):
        db_session.add(
            GenerationStep(
                generation_id=generation.id,
                step_no=no,
                step_code=code,
                type="text" if code == "script" else "video",
                status="queued",
                input_json={},
            )
        )
    job = GenerationJob(generation_id=generation.id, status="queued", payload={})
    db_session.add(job)
    await db_session.commit()
    return generation, job


@pytest.mark.asyncio
async def test_pipeline_completes_only_with_valid_video(
    db_session, test_user, monkeypatch, fake_storage
):
    from app.workers import pipeline_tasks

    monkeypatch.setattr(settings, "FFPROBE_PATH", "")
    generation, job = await _make_generation(db_session, test_user)
    adapter = FakeAdapter(
        VideoJobStatus(provider_job_id="provider-123", status="succeeded", video_bytes=valid_mp4())
    )
    monkeypatch.setattr(pipeline_tasks, "resolve_video_adapter", AsyncMock(return_value=adapter))
    monkeypatch.setattr(
        pipeline_tasks,
        "generate_preview_for_generation",
        AsyncMock(return_value={"preview_url": None}),
    )
    monkeypatch.setattr(
        pipeline_tasks,
        "ScriptGenerationService",
        lambda db: type(
            "S", (), {"generate_script": AsyncMock(return_value={"script": "С днём рождения!"})}
        )(),
    )
    monkeypatch.setattr(pipeline_tasks, "async_session", lambda: SessionContext(db_session))

    await pipeline_tasks._execute_pipeline(str(generation.id))

    await db_session.refresh(generation)
    assert generation.status == "completed"
    output = generation.output_json
    assert output["provider_job_id"] == "provider-123"
    assert output["duration_sec"] == 6.0
    assert output["byte_size"] == len(valid_mp4())
    assert output["video_object_key"].startswith(f"outputs/{generation.project_id}/")
    assert fake_storage.objects[output["video_object_key"]] == valid_mp4()


@pytest.mark.asyncio
async def test_pipeline_fails_without_completing_on_provider_error(db_session, test_user, monkeypatch):
    from app.workers import pipeline_tasks

    generation, job = await _make_generation(db_session, test_user)
    adapter = FakeAdapter(
        VideoJobStatus(provider_job_id="p", status="failed", error="provider down")
    )
    monkeypatch.setattr(pipeline_tasks, "resolve_video_adapter", AsyncMock(return_value=adapter))
    monkeypatch.setattr(
        pipeline_tasks,
        "ScriptGenerationService",
        lambda db: type(
            "S", (), {"generate_script": AsyncMock(return_value={"script": "текст"})}
        )(),
    )
    monkeypatch.setattr(pipeline_tasks, "async_session", lambda: SessionContext(db_session))

    await pipeline_tasks._execute_pipeline(str(generation.id))
    await db_session.refresh(generation)
    assert generation.status == "failed"
    assert generation.error_code == "video_generation_error"
    await db_session.refresh(job)
    assert job.status == "failed"


class SessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False
