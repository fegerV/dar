"""Helpers shared by generation workers.

Only real media bytes are uploaded. The old ``upload_placeholder_video``
wrote a 32-byte stub that ffprobe could not read; it has been removed.
"""

import io
from uuid import UUID

from app.core.config import settings
from app.integrations.storage.factory import get_storage_provider
from app.models.generation import GenerationStep
from app.services.generations.video_adapter import InvalidVideoError, VideoProbe


def estimate_eta(steps: list[GenerationStep], current_idx: int) -> int | None:
    durations: list[float] = []
    for step in steps[: current_idx + 1]:
        if step.started_at is not None and step.completed_at is not None:
            durations.append((step.completed_at - step.started_at).total_seconds())
    if not durations:
        return None
    avg = sum(durations) / len(durations)
    remaining = len(steps) - (current_idx + 1)
    return int(avg * remaining)


def video_object_keys(project_id: UUID, generation_id: UUID) -> tuple[str, str]:
    prefix = f"outputs/{project_id}/{generation_id}"
    return f"{prefix}/final.mp4", f"{prefix}/thumb.jpg"


async def upload_video_asset(
    project_id: UUID,
    generation_id: UUID,
    video_bytes: bytes,
    thumbnail_bytes: bytes | None = None,
) -> dict:
    """Validate and persist a real video, returning object keys (never URLs).

    Signed URLs are generated at delivery time so they cannot go stale in a
    stored ``output_json``.
    """
    probe: VideoProbe = await _probe(video_bytes)
    from app.services.generations.video_adapter import validate_lite_video

    validate_lite_video(probe)

    storage = get_storage_provider()
    bucket = settings.MINIO_BUCKET
    video_key, thumb_key = video_object_keys(project_id, generation_id)

    await storage.upload(
        bucket=bucket,
        object_key=video_key,
        data=io.BytesIO(video_bytes),
        content_type="video/mp4",
    )
    if thumbnail_bytes:
        await storage.upload(
            bucket=bucket,
            object_key=thumb_key,
            data=io.BytesIO(thumbnail_bytes),
            content_type="image/jpeg",
        )

    return {
        "video_object_key": video_key,
        "thumbnail_object_key": thumb_key if thumbnail_bytes else None,
        "bucket": bucket,
        "duration_sec": round(probe.duration_sec, 3),
        "width": probe.width,
        "height": probe.height,
        "fps": round(probe.fps, 3),
        "codec_name": probe.codec_name,
        "probe_source": probe.source,
        "byte_size": len(video_bytes),
    }


async def refresh_signed_urls(output_json: dict | None) -> dict:
    """Refresh short-lived links from durable object keys before issuing them."""
    output = dict(output_json or {})
    video_key = output.get("video_object_key")
    if not video_key:
        return output
    try:
        storage = get_storage_provider()
        bucket = output.get("bucket") or settings.MINIO_BUCKET
        ttl = settings.STORAGE_SIGNED_URL_TTL_SECONDS
        output["video_url"] = await storage.generate_presigned_url(
            bucket=bucket, object_key=video_key, expires_in=ttl
        )
        thumb_key = output.get("thumbnail_object_key")
        if thumb_key:
            output["thumbnail_url"] = await storage.generate_presigned_url(
                bucket=bucket, object_key=thumb_key, expires_in=ttl
            )
        for key, target in (
            ("preview_object_key", "preview_url"),
            ("preview_thumbnail_object_key", "preview_thumbnail_url"),
        ):
            object_key = output.get(key)
            if object_key:
                output[target] = await storage.generate_presigned_url(
                    bucket=bucket, object_key=object_key, expires_in=ttl
                )
        output["signed_url_expires_in"] = ttl
    except Exception as exc:  # noqa: BLE001 - storage outage must not erase keys
        import logging

        logging.getLogger(__name__).warning("Could not refresh signed URLs: %s", exc)
        output["signed_url_error"] = str(exc)
    return output


async def _probe(video_bytes: bytes) -> VideoProbe:
    from app.services.generations.video_adapter import probe_video

    probe = await probe_video(video_bytes)
    if probe.duration_sec <= 0:
        raise InvalidVideoError("Video has no playable duration")
    return probe
