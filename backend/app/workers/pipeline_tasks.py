import asyncio
import logging
from datetime import UTC, datetime
from uuid import UUID

from celery import shared_task
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models.generation import Generation, GenerationJob, GenerationStep
from app.models.intelligence import GenerationFailure
from app.models.project import Project
from app.repositories.generations import GenerationRepository
from app.schemas.quality import QualityCheckRequest
from app.services.generations.video_adapter import (
    BaseVideoAdapter,
    VideoGenerationError,
    VideoJobStatus,
    VideoRequest,
    download_video,
    resolve_video_adapter,
)
from app.services.intelligence.failure_analyzer import FailureAnalyzer, RecipeService
from app.services.intelligence.preflight import ImagePreflightService
from app.services.intelligence.prompt_repair import PromptRepairService
from app.services.lab.runner import run_benchmark_task
from app.services.preview.service import generate_preview_for_generation
from app.services.quality.service import QualityGateService
from app.services.script_generation.service import ScriptGenerationService
from app.workers.utils import estimate_eta, refresh_signed_urls, upload_video_asset

logger = logging.getLogger(__name__)

engine = create_async_engine(settings.DATABASE_URL, echo=False)
async_session = async_sessionmaker(engine, expire_on_commit=False)

REQUIRED_STEP_CODES = frozenset({"script", "video"})


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def execute_pipeline(self, generation_id: str):
    asyncio.run(_execute_pipeline(generation_id))


async def _refresh_generation(db, generation: Generation) -> Generation | None:
    db.expire(generation)
    return await db.get(Generation, generation.id)


async def _is_cancelled(db, generation_id: UUID) -> bool:
    status = await db.scalar(select(Generation.status).where(Generation.id == generation_id))
    return status in ("cancelled", "failed")


async def _fail_generation(
    db, generation: Generation, job: GenerationJob | None, code: str, message: str
) -> None:
    generation.status = "failed"
    generation.error_code = code
    generation.error_message = message
    generation.completed_at = datetime.now(UTC)
    if job:
        job.status = "failed"
        job.last_error = f"{code}: {message}"
        job.finished_at = datetime.now(UTC)
    await db.commit()
    # Product rule: an unsuccessful generation returns the reserved right.
    try:
        from app.services.generations.service import release_generation_reservation

        await release_generation_reservation(db, generation)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not release reservation for %s: %s", generation.id, exc)


async def _execute_pipeline(generation_id: str):
    gen_uuid = UUID(generation_id)
    async with async_session() as db:
        result = await db.execute(select(Generation).where(Generation.id == gen_uuid))
        generation = result.scalar_one_or_none()
        if generation is None:
            logger.error("Generation not found: %s", generation_id)
            return

        job_result = await db.execute(
            select(GenerationJob)
            .where(GenerationJob.generation_id == gen_uuid)
            .order_by(GenerationJob.created_at.asc())
            .limit(1)
        )
        job = job_result.scalar_one_or_none()

        # Duplicate delivery: never run the same operation twice.
        if generation.status in ("completed", "failed", "cancelled"):
            if job and job.status == "queued":
                job.status = "finished" if generation.status == "completed" else job.status
                job.finished_at = datetime.now(UTC)
                await db.commit()
            logger.info("Generation %s already terminal (%s); skipping", generation_id, generation.status)
            return

        generation.status = "processing"
        generation.started_at = datetime.now(UTC)
        if job:
            job.status = "running"
            job.started_at = datetime.now(UTC)
            job.attempts = (job.attempts or 0) + 1
        await db.commit()

        try:
            adapter = await resolve_video_adapter(db)
        except VideoGenerationError as exc:
            logger.error("Video adapter unavailable for %s: %s", generation.id, exc)
            await _fail_generation(db, generation, job, exc.code, str(exc))
            return

        try:
            preflight = ImagePreflightService(db)
            image_url = (generation.input_json or {}).get("image_url")
            if image_url:
                await preflight.analyze(
                    generation.id,
                    image_url,
                    (generation.input_json or {}).get("image_metadata"),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Image preflight failed for %s: %s", generation.id, exc)

        steps_result = await db.execute(
            select(GenerationStep)
            .where(GenerationStep.generation_id == gen_uuid)
            .order_by(GenerationStep.step_no.asc())
        )
        steps = list(steps_result.scalars().all())
        total = len(steps) or 1

        project_owner_id = await db.scalar(
            select(Project.owner_user_id).where(Project.id == generation.project_id)
        )

        provider_job_id: str | None = (generation.output_json or {}).get("provider_job_id")
        video_bytes: bytes | None = None
        approved_script = str((generation.input_json or {}).get("approved_script") or "")

        for idx, step in enumerate(steps):
            if await _is_cancelled(db, gen_uuid):
                if job:
                    job.status = "cancelled"
                    job.finished_at = datetime.now(UTC)
                    await db.commit()
                return

            step.status = "processing"
            step.started_at = datetime.now(UTC)
            await db.commit()

            try:
                if step.step_code == "script":
                    owner_user_id = generation.requested_by_user_id or project_owner_id
                    if owner_user_id is None:
                        raise VideoGenerationError(
                            "Could not resolve project owner for script generation"
                        )
                    script_result = await ScriptGenerationService(db).generate_script(
                        project_id=generation.project_id,
                        owner_user_id=owner_user_id,
                        generation_step_id=step.id,
                    )
                    if not approved_script:
                        approved_script = str(script_result.get("script") or "")
                    if not approved_script.strip():
                        raise VideoGenerationError("Approved script is empty")
                elif step.step_code == "voice":
                    # Lite does not require a generated voice track. If no voice
                    # provider produced audio, mark the step skipped explicitly —
                    # never "completed" with an empty result.
                    step.status = "skipped"
                    step.output_json = {"result": "skipped", "reason": "lite_has_no_voice"}
                    step.completed_at = datetime.now(UTC)
                elif step.step_code == "video":
                    request = VideoRequest(
                        generation_id=str(generation.id),
                        prompt=approved_script,
                        image_url=(generation.input_json or {}).get("image_url"),
                        duration_sec=settings.LITE_DURATION_SEC,
                        width=settings.LITE_WIDTH,
                        height=settings.LITE_HEIGHT,
                        fps=settings.LITE_FPS,
                        template_code=(generation.input_json or {}).get("template_code"),
                    )
                    status = await _obtain_video(adapter, request, provider_job_id)
                    provider_job_id = status.provider_job_id
                    output = dict(generation.output_json or {})
                    output["provider"] = adapter.name
                    output["provider_job_id"] = provider_job_id
                    generation.output_json = output
                    await db.commit()

                    video_bytes = status.video_bytes or await download_video(status.video_url or "")
                    asset = await upload_video_asset(
                        generation.project_id, generation.id, video_bytes
                    )
                    output = dict(generation.output_json or {})
                    output.update(asset)
                    output.update(
                        {
                            "scene_description": approved_script,
                            "prompt": approved_script,
                            "audio_ok": False,
                            "face_count": None,
                        }
                    )
                    generation.output_json = output
                    step.output_json = {
                        "result": "ok",
                        "provider": adapter.name,
                        "provider_job_id": provider_job_id,
                        "byte_size": asset["byte_size"],
                    }
                elif step.step_code == "preview":
                    if not video_bytes:
                        raise VideoGenerationError("Preview requested before the video exists")
                    presigned = await refresh_signed_urls(generation.output_json)
                    preview = await generate_preview_for_generation(
                        video_url=presigned["video_url"],
                        project_id=generation.project_id,
                        generation_id=generation.id,
                    )
                    output = dict(generation.output_json or {})
                    if preview.get("preview_url"):
                        output["preview_url"] = preview["preview_url"]
                        output["preview_thumbnail_url"] = preview.get("preview_thumbnail_url")
                        output["preview_object_key"] = preview.get("preview_object_key")
                        output["preview_thumbnail_object_key"] = preview.get(
                            "preview_thumbnail_object_key"
                        )
                        output["bucket"] = preview.get("bucket") or output.get("bucket")
                    generation.output_json = output
                    step.output_json = {"result": "ok", "generated": bool(preview.get("preview_url"))}
                else:
                    step.output_json = {"result": "ok", "step": step.step_code}

                if step.status == "processing":
                    step.status = "completed"
                step.completed_at = datetime.now(UTC)
            except Exception as exc:  # noqa: BLE001
                code = exc.code if isinstance(exc, VideoGenerationError) else "pipeline_step_error"
                logger.warning("Step %s failed for %s: %s", step.step_code, generation.id, exc)
                step.status = "failed"
                step.error_code = code
                step.error_message = str(exc)
                await db.commit()
                if step.step_code in REQUIRED_STEP_CODES:
                    await _fail_generation(db, generation, job, code, str(exc))
                    if provider_job_id:
                        await adapter.cancel(provider_job_id)
                    return

            generation.progress = int((idx + 1) / total * 100)
            generation.current_step = step.step_code
            generation.estimated_seconds = estimate_eta(steps, idx)
            await db.commit()

        output = dict(generation.output_json or {})
        if not output.get("video_object_key"):
            await _fail_generation(
                db, generation, job, "video_missing", "No validated video was stored"
            )
            return

        generation.status = "completed"
        generation.progress = 100
        generation.completed_at = datetime.now(UTC)
        generation.output_json = await refresh_signed_urls(output)
        if job:
            job.status = "finished"
            job.finished_at = datetime.now(UTC)
        await db.commit()
        logger.info("Pipeline %s completed with a validated MP4", generation_id)

        try:
            quality = QualityGateService(db)
            quality_response = await quality.run_quality_checks(
                QualityCheckRequest(
                    generation_id=gen_uuid,
                    asset_ids=[],
                    prompt=approved_script,
                )
            )
            if quality_response.final_status == "rejected":
                await _targeted_regeneration(db, generation, quality_response)
            else:
                # The quality gate marks rows "review" for manual triage; it
                # must not undo a successfully validated and stored result.
                current = await db.get(Generation, gen_uuid)
                if current is not None and current.status == "review":
                    current.status = "completed"
                    current.output_json = await refresh_signed_urls(current.output_json)
                    await db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Quality gate failed for %s: %s", generation.id, exc)


async def _obtain_video(
    adapter: BaseVideoAdapter, request: VideoRequest, provider_job_id: str | None
) -> VideoJobStatus:
    """Start or resume a provider job, polling until it reaches a terminal state."""
    status = await adapter.start(request) if not provider_job_id else await adapter.poll(provider_job_id)
    deadline = asyncio.get_running_loop().time() + settings.VIDEO_POLL_TIMEOUT_SECONDS
    while status.status in ("queued", "processing"):
        if asyncio.get_running_loop().time() >= deadline:
            raise VideoGenerationError("Timed out waiting for the video provider")
        await asyncio.sleep(settings.VIDEO_POLL_INTERVAL_SECONDS)
        status = await adapter.poll(status.provider_job_id)
    if status.status == "failed":
        raise VideoGenerationError(f"Video provider failed: {status.error or 'unknown error'}")
    if status.status == "cancelled":
        raise VideoGenerationError("Video provider cancelled the job")
    if not status.video_url and not status.video_bytes:
        raise VideoGenerationError("Video provider finished without a video file")
    return status


async def _targeted_regeneration(db, generation: Generation, quality_response) -> None:
    critic = quality_response.critic or {}
    quality_checks = (generation.output_json or {}).get("quality_checks", {})
    analyzer = FailureAnalyzer()
    repair = PromptRepairService(db)
    recipe_service = RecipeService(db)

    failure_codes = analyzer.analyze(
        critic.raw_response if hasattr(critic, "raw_response") else {},
        quality_checks,
    )
    recipe = await recipe_service.get_best_recipe(getattr(generation, "template_code", None) or "")

    repaired = repair.repair(
        failure_codes=failure_codes,
        current_prompt=getattr(generation, "prompt", None),
        current_negative=(generation.output_json or {}).get("negative_prompt"),
        recipe=recipe,
    )

    failure = GenerationFailure(
        generation_id=generation.id,
        failure_codes=failure_codes,
        repaired_prompt=repaired.get("repaired_prompt"),
        repaired_negative=repaired.get("repaired_negative"),
        repaired_model=recipe.model_name if recipe else None,
        repaired_template=recipe.template_code if recipe else None,
        attempt=(generation.output_json or {}).get("quality_attempt") or 1,
        critic_overall=critic.overall if hasattr(critic, "overall") else None,
        critic_decision=critic.decision if hasattr(critic, "decision") else None,
        raw_critic=critic.raw_response if hasattr(critic, "raw_response") else {},
    )
    db.add(failure)
    await db.flush()

    generation.input_json = dict(generation.input_json or {})
    generation.input_json["approved_script"] = repaired.get("repaired_prompt")
    if recipe:
        generation.input_json["model_name"] = recipe.model_name
        generation.input_json["template_code"] = recipe.template_code
    generation.status = "retry"
    await GenerationRepository(db).update(generation)
    await db.commit()

    execute_pipeline.apply_async(args=[str(generation.id)], countdown=10)


@shared_task(bind=True, max_retries=2, default_retry_delay=30)
def run_benchmark(self, benchmark_id: str):
    """Run a single benchmark asynchronously."""
    return asyncio.run(run_benchmark_task(benchmark_id))
