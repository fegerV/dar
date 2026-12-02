"""Real video generation adapter and media validation for the Lite pipeline.

The adapter is configured through the existing ``ai_providers`` table (admin
panel) rather than hardcoded provider hosts.  A test adapter is available only
when it is explicitly enabled in a non-production environment.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import struct
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.admin import AIProvider

logger = logging.getLogger(__name__)

JobStatus = Literal["queued", "processing", "succeeded", "failed", "cancelled"]


class VideoGenerationError(Exception):
    """Base error for the video generation stage."""

    code = "video_generation_error"


class ProviderNotConfiguredError(VideoGenerationError):
    code = "video_provider_not_configured"


class ProviderJobError(VideoGenerationError):
    code = "video_provider_error"


class InvalidVideoError(VideoGenerationError):
    code = "invalid_video"


@dataclass(frozen=True)
class VideoRequest:
    """Everything the adapter needs to render one Lite greeting."""

    generation_id: str
    prompt: str
    image_url: str | None
    duration_sec: int
    width: int
    height: int
    fps: int
    template_code: str | None = None


@dataclass
class VideoJobStatus:
    provider_job_id: str
    status: JobStatus
    video_url: str | None = None
    video_bytes: bytes | None = None
    error: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VideoProbe:
    duration_sec: float
    width: int
    height: int
    codec_name: str
    fps: float
    container: str
    source: str


class BaseVideoAdapter(ABC):
    name: str

    @abstractmethod
    async def start(self, request: VideoRequest) -> VideoJobStatus:
        """Create a provider job. Must be safe to call with the same id twice."""

    @abstractmethod
    async def poll(self, provider_job_id: str) -> VideoJobStatus:
        """Return the current state of a previously created provider job."""

    @abstractmethod
    async def cancel(self, provider_job_id: str) -> None:
        """Ask the provider to stop the job. Must not raise on 'not found'."""


class PolzaVideoAdapter(BaseVideoAdapter):
    """HTTP video adapter for an OpenAI-compatible provider such as Polza.ai.

    Endpoint paths may be overridden per provider through ``AIProvider.config``:
    ``start_path``, ``status_path`` and ``cancel_path``.
    """

    def __init__(self, provider: AIProvider):
        self.provider = provider
        self.name = provider.name
        self.base_url = provider.base_url.rstrip("/")
        self.api_key = provider.api_key_encrypted
        self.model = (
            (provider.config or {}).get("video_model")
            or provider.default_model
            or settings.VIDEO_MODEL
        )
        cfg = provider.config or {}
        self.start_path = cfg.get("start_path", "/video/generations")
        self.status_path = cfg.get("status_path", "/video/generations/{job_id}")
        self.cancel_path = cfg.get("cancel_path", "/video/generations/{job_id}")

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        if idempotency_key:
            # Stable across retries: the provider deduplicates on this header.
            headers["Idempotency-Key"] = idempotency_key
        return headers

    @staticmethod
    def _as_status(raw: dict[str, Any]) -> JobStatus:
        value = str(raw.get("status") or raw.get("state") or "queued").lower()
        mapping: dict[str, JobStatus] = {
            "queued": "queued",
            "pending": "queued",
            "submitted": "queued",
            "processing": "processing",
            "in_progress": "processing",
            "running": "processing",
            "succeeded": "succeeded",
            "success": "succeeded",
            "completed": "succeeded",
            "failed": "failed",
            "error": "failed",
            "cancelled": "cancelled",
            "canceled": "cancelled",
        }
        return mapping.get(value, "queued")

    @classmethod
    def _parse(cls, raw: dict[str, Any], provider_job_id: str | None = None) -> VideoJobStatus:
        job_id = (
            provider_job_id
            or raw.get("id")
            or raw.get("job_id")
            or raw.get("task_id")
            or raw.get("request_id")
        )
        if not job_id:
            raise ProviderJobError("Video provider response has no job id")
        payload = raw.get("output") or raw.get("result") or {}
        if not isinstance(payload, dict):
            payload = {}
        videos = raw.get("videos") or []
        first_video = videos[0] if videos and isinstance(videos[0], dict) else {}
        video_url = (
            raw.get("video_url")
            or payload.get("video_url")
            or payload.get("url")
            or first_video.get("url")
        )
        return VideoJobStatus(
            provider_job_id=str(job_id),
            status=cls._as_status(raw),
            video_url=str(video_url) if video_url else None,
            error=str(raw.get("error")) if raw.get("error") else None,
            raw=raw,
        )

    async def start(self, request: VideoRequest) -> VideoJobStatus:
        body: dict[str, Any] = {
            "model": self.model,
            "prompt": request.prompt,
            "image_url": request.image_url,
            "duration_sec": request.duration_sec,
            "width": request.width,
            "height": request.height,
            "fps": request.fps,
            "template_code": request.template_code,
        }
        timeout = httpx.Timeout(settings.VIDEO_REQUEST_TIMEOUT_SECONDS)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await asyncio.wait_for(
                    client.post(
                        f"{self.base_url}{self.start_path}",
                        headers=self._headers(idempotency_key=request.generation_id),
                        json={k: v for k, v in body.items() if v is not None},
                    ),
                    timeout=settings.VIDEO_REQUEST_TIMEOUT_SECONDS + 1,
                )
                response.raise_for_status()
                return self._parse(response.json())
        except (httpx.HTTPError, ValueError, TimeoutError) as exc:
            raise ProviderJobError(f"Video provider start failed: {exc}") from exc

    async def poll(self, provider_job_id: str) -> VideoJobStatus:
        timeout = httpx.Timeout(settings.VIDEO_REQUEST_TIMEOUT_SECONDS)
        path = self.status_path.format(job_id=provider_job_id)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await asyncio.wait_for(
                    client.get(f"{self.base_url}{path}", headers=self._headers()),
                    timeout=settings.VIDEO_REQUEST_TIMEOUT_SECONDS + 1,
                )
                response.raise_for_status()
                return self._parse(response.json(), provider_job_id=provider_job_id)
        except (httpx.HTTPError, ValueError, TimeoutError) as exc:
            raise ProviderJobError(f"Video provider poll failed: {exc}") from exc

    async def cancel(self, provider_job_id: str) -> None:
        timeout = httpx.Timeout(settings.VIDEO_REQUEST_TIMEOUT_SECONDS)
        path = self.cancel_path.format(job_id=provider_job_id)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                await client.request(
                    "DELETE", f"{self.base_url}{path}", headers=self._headers()
                )
        except httpx.HTTPError as exc:
            # Cancellation is best effort: the local job is already terminal.
            logger.warning("Video provider cancel failed for %s: %s", provider_job_id, exc)


class TestVideoAdapter(BaseVideoAdapter):
    """Deterministic adapter used only in an explicitly enabled test env.

    It renders a real (synthetic) MP4 with ffmpeg so the rest of the pipeline —
    probing, storage upload and preview — is exercised exactly as in prod.
    """

    name = "test_video"

    def __init__(self):
        self._jobs: dict[str, VideoJobStatus] = {}

    async def start(self, request: VideoRequest) -> VideoJobStatus:
        job = VideoJobStatus(
            provider_job_id=f"test-{request.generation_id}",
            status="succeeded",
            video_bytes=await self._render(request),
            raw={"adapter": self.name},
        )
        self._jobs[job.provider_job_id] = job
        return job

    async def poll(self, provider_job_id: str) -> VideoJobStatus:
        job = self._jobs.get(provider_job_id)
        if job is None:
            raise ProviderJobError(f"Unknown test video job {provider_job_id}")
        return job

    async def cancel(self, provider_job_id: str) -> None:
        self._jobs.pop(provider_job_id, None)

    @staticmethod
    async def _render(request: VideoRequest) -> bytes:
        import ffmpeg

        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "video.mp4")
            stream = ffmpeg.input(
                f"color=c=black:s={request.width}x{request.height}:"
                f"d={request.duration_sec}:r={request.fps}",
                f="lavfi",
            )
            await asyncio.to_thread(
                lambda: stream.output(
                    path, c="libx264", pix_fmt="yuv420p", t=request.duration_sec, movflags="+faststart"
                ).overwrite_output().run(capture_stdout=True, capture_stderr=True)
            )
            with open(path, "rb") as handle:
                return handle.read()


async def resolve_video_adapter(db: AsyncSession) -> BaseVideoAdapter:
    """Select exactly one configured video adapter or fail with a clear status."""
    if settings.VIDEO_PROVIDER_NAME:
        provider = await db.scalar(
            select(AIProvider).where(
                AIProvider.name == settings.VIDEO_PROVIDER_NAME,
                AIProvider.enabled.is_(True),
            )
        )
    else:
        provider = await db.scalar(
            select(AIProvider)
            .where(AIProvider.provider_type == "video", AIProvider.enabled.is_(True))
            .order_by(AIProvider.priority.desc(), AIProvider.name.asc())
        )
    if provider is None:
        if settings.ALLOW_TEST_VIDEO_ADAPTER and settings.APP_ENV in ("testing", "development"):
            return TestVideoAdapter()
        raise ProviderNotConfiguredError(
            "Video generation is not configured: no enabled video provider in ai_providers. "
            "Add one in the admin panel or set VIDEO_PROVIDER_NAME."
        )
    return PolzaVideoAdapter(provider)


async def download_video(url: str) -> bytes:
    """Fetch provider output with a timeout and a hard size cap."""
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise InvalidVideoError("Provider returned an unsafe video URL")
    timeout = httpx.Timeout(settings.VIDEO_REQUEST_TIMEOUT_SECONDS)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes(64 * 1024):
                total += len(chunk)
                if total > settings.VIDEO_MAX_DOWNLOAD_BYTES:
                    raise InvalidVideoError("Provider video exceeds the maximum allowed size")
                chunks.append(chunk)
    return b"".join(chunks)


async def probe_video(data: bytes) -> VideoProbe:
    """Probe an MP4 with ffprobe; use a structural parser when ffprobe is absent."""
    if not data:
        raise InvalidVideoError("Video file is empty")
    if data[4:8] != b"ftyp":
        raise InvalidVideoError("Video file is not an MP4 container")

    ffprobe = settings.FFPROBE_PATH
    if ffprobe:
        try:
            return await _probe_with_ffprobe(data, ffprobe)
        except FileNotFoundError:
            logger.warning("ffprobe not found at %s; using structural MP4 parser", ffprobe)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise InvalidVideoError(f"ffprobe could not read the video: {exc}") from exc
    return _probe_mp4_structurally(data)


async def _probe_with_ffprobe(data: bytes, executable: str) -> VideoProbe:
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as handle:
        handle.write(data)
        path = handle.name
    try:
        process = await asyncio.create_subprocess_exec(
            executable,
            "-v", "error", "-show_format", "-show_streams", "-of", "json", path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
        if process.returncode != 0:
            raise InvalidVideoError(
                f"ffprobe rejected the video: {stderr.decode(errors='replace').strip()}"
            )
        info = json.loads(stdout)
        video_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
        if not video_streams:
            raise InvalidVideoError("Video has no video stream")
        stream = video_streams[0]
        duration = float(info.get("format", {}).get("duration") or stream.get("duration") or 0)
        fps_raw = str(stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1")
        num, _, den = fps_raw.partition("/")
        fps = float(num) / float(den) if den and float(den) else 0.0
        return VideoProbe(
            duration_sec=duration,
            width=int(stream.get("width") or 0),
            height=int(stream.get("height") or 0),
            codec_name=str(stream.get("codec_name") or ""),
            fps=fps,
            container=str(info.get("format", {}).get("format_name") or "mp4"),
            source="ffprobe",
        )
    finally:
        os.unlink(path)


def _find_box(data: bytes, box_type: bytes, start: int = 0, end: int | None = None) -> tuple[int, int] | None:
    """Return (payload_start, payload_end) for the first top-level box of type."""
    end = len(data) if end is None else end
    pos = start
    while pos + 8 <= end:
        size = struct.unpack_from(">I", data, pos)[0]
        kind = data[pos + 4:pos + 8]
        header = 8
        if size == 1:
            if pos + 16 > end:
                return None
            size = struct.unpack_from(">Q", data, pos + 8)[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            return None
        if kind == box_type:
            return pos + header, pos + size
        pos += size
    return None


def _probe_mp4_structurally(data: bytes) -> VideoProbe:
    """Minimal MP4 validation for environments without ffprobe installed.

    This verifies real container structure (ftyp + moov + mdat + mvhd), never
    the truncated 32-byte stub that used to be uploaded as a "video".
    """
    moov = _find_box(data, b"moov")
    mdat = _find_box(data, b"mdat")
    if moov is None or mdat is None:
        raise InvalidVideoError("MP4 is missing required moov/mdat boxes")
    mvhd = _find_box(data, b"mvhd", moov[0], moov[1])
    tkhd = _find_box(data, b"tkhd", moov[0], moov[1])
    if mvhd is None or tkhd is None:
        raise InvalidVideoError("MP4 is missing mvhd/tkhd boxes")
    if mvhd[1] - mvhd[0] < 20 or tkhd[1] - tkhd[0] < 84:
        raise InvalidVideoError("MP4 header boxes are truncated")
    tkhd_version = data[tkhd[0]]
    # ISO BMFF tkhd payload: v0 width/height are at 76/80, v1 at 88/92
    # (version 1 has 64-bit creation/modification/duration fields).
    required_tkhd_bytes = 96 if tkhd_version == 1 else 84
    if tkhd[1] - tkhd[0] < required_tkhd_bytes:
        raise InvalidVideoError("MP4 tkhd box is truncated")
    version = data[mvhd[0]]
    # v1 stores 64-bit creation/modification/duration fields, so it needs
    # 32 payload bytes instead of the 20 bytes required by v0.
    if version == 1 and mvhd[1] - mvhd[0] < 32:
        raise InvalidVideoError("MP4 mvhd box is truncated")
    if version == 1:
        timescale = struct.unpack_from(">I", data, mvhd[0] + 20)[0]
        duration = struct.unpack_from(">Q", data, mvhd[0] + 24)[0]
    else:
        timescale = struct.unpack_from(">I", data, mvhd[0] + 12)[0]
        duration = struct.unpack_from(">I", data, mvhd[0] + 16)[0]
    if not timescale or not duration:
        raise InvalidVideoError("MP4 has no duration")
    width_offset = 88 if tkhd_version == 1 else 76
    width = struct.unpack_from(">I", data, tkhd[0] + width_offset)[0] >> 16
    height = struct.unpack_from(">I", data, tkhd[0] + width_offset + 4)[0] >> 16
    return VideoProbe(
        duration_sec=float(duration) / float(timescale),
        width=int(width),
        height=int(height),
        codec_name="unknown",
        fps=0.0,
        container="mp4",
        source="structural",
    )


def validate_lite_video(probe: VideoProbe) -> None:
    """Enforce the Lite contract: a playable ~6 second MP4."""
    if probe.duration_sec <= 0:
        raise InvalidVideoError("Video has zero duration")
    tolerance = settings.VIDEO_DURATION_TOLERANCE_SEC
    if abs(probe.duration_sec - settings.LITE_DURATION_SEC) > tolerance:
        raise InvalidVideoError(
            f"Video duration {probe.duration_sec:.2f}s is outside the Lite contract "
            f"({settings.LITE_DURATION_SEC}s +/- {tolerance}s)"
        )
    if probe.width <= 0 or probe.height <= 0:
        raise InvalidVideoError("Video has invalid dimensions")
    if probe.source == "ffprobe" and probe.codec_name not in ("h264", "hevc", "av1", "vp9"):
        raise InvalidVideoError(f"Unsupported video codec: {probe.codec_name}")
