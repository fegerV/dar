import asyncio
import logging
from datetime import UTC, datetime
from uuid import UUID

from celery import shared_task
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models.generation import Generation, GenerationJob
from app.services.generations.service import requeue_pending_jobs
from app.services.queue_control import is_queue_paused
from app.workers.pipeline_tasks import execute_pipeline

logger = logging.getLogger(__name__)

engine = create_async_engine(settings.DATABASE_URL, echo=False)
async_session = async_sessionmaker(engine, expire_on_commit=False)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def process_generation_job(self, job_id: str):
    """Process a generation job by delegating to the real pipeline executor."""
    outcome = asyncio.run(_process_generation_job(job_id))
    if outcome == "queue_paused":
        # The operator paused the queue: keep the job pending without
        # consuming retry attempts.
        raise self.retry(countdown=60, max_retries=None)


async def _process_generation_job(job_id: str) -> str | None:
    job_uuid = UUID(job_id)
    async with async_session() as db:
        job = await db.get(GenerationJob, job_uuid)
        if job is None:
            logger.error("Job not found: %s", job_id)
            return None

        generation = await db.get(Generation, job.generation_id)
        if generation is None:
            logger.error("Generation not found for job: %s", job_id)
            return None

        # Duplicate delivery must reuse the same operation, never re-run it.
        if generation.status in ("completed", "failed", "cancelled"):
            job.status = "finished" if generation.status == "completed" else job.status
            job.finished_at = generation.completed_at
            await db.commit()
            logger.info("Job %s: generation already %s, skipping", job_id, generation.status)
            return None
        if job.status in ("running", "finished"):
            logger.info("Job %s already %s, skipping duplicate delivery", job_id, job.status)
            return None

        # Honour the admin "pause queue" switch before handing work off.
        if await is_queue_paused(db):
            logger.info("Queue is paused; deferring generation %s", generation.id)
            return "queue_paused"

        job.status = "running"
        job.started_at = job.started_at or datetime.now(UTC)
        await db.commit()

        logger.info("Delegating generation %s to execute_pipeline", generation.id)
        try:
            execute_pipeline.delay(str(generation.id))
        except Exception as exc:  # noqa: BLE001 - broker outage must be recoverable
            job.status = "queued"
            job.last_error = f"dispatch failed: {exc}"
            await db.commit()
            raise
    return None


@shared_task(bind=True, max_retries=1)
def requeue_generation_jobs(self):
    """Recover queued jobs after a Redis outage or a worker restart."""

    async def _run() -> int:
        async with async_session() as db:
            return await requeue_pending_jobs(db)

    count = asyncio.run(_run())
    logger.info("Recovered %s pending generation jobs", count)
    return count
