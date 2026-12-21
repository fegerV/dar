import hashlib
import logging
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ConflictException, NotFoundException, ValidationException
from app.models.generation import Generation, GenerationJob, GenerationStep
from app.models.payment import Entitlement, Payment
from app.models.project import Project
from app.repositories.generations import GenerationRepository
from app.repositories.projects import ProjectRepository
from app.schemas.generation import GenerationResponse, GenerationStartRequest
from app.services.generations.video_adapter import (
    ProviderNotConfiguredError,
    VideoGenerationError,
    resolve_video_adapter,
)
from app.workers.utils import refresh_signed_urls

logger = logging.getLogger(__name__)


class GenerationService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = GenerationRepository(db)
        self.project_repo = ProjectRepository(db)

    @staticmethod
    def _idempotency_key(project_id: UUID, body: GenerationStartRequest) -> str:
        if body.idempotency_key:
            return body.idempotency_key
        seed = f"{project_id}:{body.approved_script or ''}:{sorted((body.variables or {}).items())}"
        key = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:120]
        # An explicit "regenerate" is a new operation, not a retry. Callers
        # that need retries across it must pass a stable idempotency_key.
        if body.force_regenerate:
            key = f"{key}-{uuid4().hex}"
        return key

    async def start_generation(
        self, project_id: UUID, user_id: UUID, body: GenerationStartRequest
    ) -> GenerationResponse:
        project = await self.project_repo.get_by_id(project_id, user_id)
        if project is None:
            raise NotFoundException("Проект не найден")

        # Fail before reserving a right or writing a job when no real adapter
        # is available. The error is explicit and can be shown to the user.
        try:
            await resolve_video_adapter(self.db)
        except ProviderNotConfiguredError as exc:
            raise ValidationException(str(exc)) from exc

        key = self._idempotency_key(project_id, body)
        previous = await self.db.scalar(
            select(Generation)
            .where(Generation.idempotency_key == key, Generation.status != "cancelled")
            .order_by(Generation.created_at.desc())
        )
        if previous is not None:
            # Re-delivered client request: reuse the same operation. If Redis
            # failed after commit, restore the queued job instead of duplicating.
            job = await self.db.scalar(
                select(GenerationJob)
                .where(GenerationJob.generation_id == previous.id)
                .order_by(GenerationJob.created_at.asc())
            )
            if job is not None and job.status == "queued" and previous.status == "queued":
                self._dispatch(job.id)
            return await self.get_generation(previous.id, user_id)

        await self._enforce_regeneration_limit(project_id, user_id, project)

        existing = await self.repo.get_latest_for_project(project_id, "final")
        if existing and existing.status in ("queued", "processing"):
            if not body.force_regenerate:
                raise ConflictException("Генерация уже запущена")
            existing.status = "cancelled"
            await self.repo.update(existing)

        variables = dict(body.variables or {})
        if body.approved_script:
            variables["approved_script"] = body.approved_script

        reservation = await self._verify_payment_or_entitlement(project_id, user_id, project)
        if reservation:
            variables["_reservation"] = reservation

        generation = Generation(
            project_id=project_id,
            type="final",
            status="queued",
            idempotency_key=key,
            input_json=variables,
            requested_by_user_id=user_id,
        )
        generation = await self.repo.create(generation)

        steps = [
            GenerationStep(
                generation_id=generation.id,
                step_no=1,
                step_code="script",
                type="text",
                status="queued",
                input_json={"brief": {}},
            ),
            GenerationStep(
                generation_id=generation.id,
                step_no=2,
                step_code="voice",
                type="audio",
                status="queued",
                input_json={"script": {}},
            ),
            GenerationStep(
                generation_id=generation.id,
                step_no=3,
                step_code="video",
                type="video",
                status="queued",
                input_json={"script": {}},
            ),
            GenerationStep(
                generation_id=generation.id,
                step_no=4,
                step_code="preview",
                type="video",
                status="queued",
                input_json={"video": {}},
            ),
        ]
        for step in steps:
            await self.repo.create_step(step)

        job = GenerationJob(
            generation_id=generation.id,
            queue_name="generation",
            status="queued",
            payload={"project_id": str(project_id), "idempotency_key": key},
        )
        await self.repo.create_job(job)

        # Job and reservation are committed together. A Redis outage after the
        # commit leaves a recoverable queued job (see requeue_pending_jobs).
        if reservation:
            await self.project_repo.update(project)
        await self.db.commit()
        self._dispatch(job.id)

        return await self.get_generation(generation.id, user_id)

    async def _enforce_regeneration_limit(
        self, project_id: UUID, user_id: UUID, project: Project
    ) -> None:
        paid_payment = await self.db.scalar(
            select(Payment.id).where(
                Payment.project_id == project_id,
                Payment.user_id == user_id,
                Payment.status == "paid",
            )
        )
        if not ((project.paid_rub or 0) > 0 or paid_payment is not None):
            return
        # Serialize concurrent regeneration attempts on the same project.
        await self.db.execute(
            select(Project.id).where(Project.id == project_id).with_for_update()
        )
        generations_count = await self.db.scalar(
            select(func.count())
            .select_from(Generation)
            .where(
                Generation.project_id == project_id,
                Generation.type == "final",
                # A permanent provider failure must not burn a paid slot.
                Generation.status != "failed",
            )
        )
        if int(generations_count or 0) >= settings.MAX_REGENERATIONS:
            raise ValidationException("Regeneration limit exceeded for this project")

    def _dispatch(self, job_id: UUID) -> None:
        try:
            from app.workers.generation_tasks import process_generation_job

            process_generation_job.apply_async(args=[str(job_id)], countdown=5)
        except Exception as exc:  # noqa: BLE001 - job stays queued for recovery
            logger.warning("Could not dispatch generation job %s: %s", job_id, exc)

    async def _verify_payment_or_entitlement(
        self, project_id: UUID, user_id: UUID, project: Project
    ) -> dict | None:
        """Verify payment right; reserve an entitlement if needed.

        Returns the reservation to persist with the generation, or None when
        the project was paid for with real money.
        """
        price = float(project.price_rub or 0)
        if project.paid_rub and float(project.paid_rub) > 0:
            return None
        paid = await self.db.scalar(
            select(Payment).where(
                Payment.project_id == project_id,
                Payment.user_id == user_id,
                Payment.status == "paid",
            )
        )
        if paid is not None:
            return None
        entitlement = await self._check_entitlement(user_id)
        if entitlement is None:
            raise ValidationException(
                "Entitlement required for free generation"
                if price <= 0
                else "Payment required before generation"
            )
        return await self._consume_entitlement(user_id, project, entitlement)

    async def _check_entitlement(self, user_id: UUID) -> Entitlement | None:
        return await self.db.scalar(
            select(Entitlement).where(
                Entitlement.user_id == user_id,
                Entitlement.code == "welcome_generation",
                Entitlement.consumed < Entitlement.quantity,
            )
        )

    async def _consume_entitlement(
        self, user_id: UUID, project: Project, entitlement: Entitlement
    ) -> dict:
        from app.repositories.entitlements import EntitlementRepository

        success = await EntitlementRepository(self.db).consume(entitlement.id, user_id, 1)
        if not success:
            raise ValidationException("Entitlement already consumed")
        # An entitlement is a free right, not a payment. Leaving paid_rub
        # untouched keeps "paid project" detection tied to real money.
        previous_paid = float(project.paid_rub or 0)
        return {
            "entitlement_id": str(entitlement.id),
            "previous_paid_rub": previous_paid,
        }

    async def get_generation(
        self, generation_id: UUID, user_id: UUID | None = None
    ) -> GenerationResponse:
        generation = await self.repo.get_by_id(generation_id)
        if generation is None:
            raise NotFoundException("Генерация не найдена")
        if user_id is not None:
            project = await self.project_repo.get_by_id(generation.project_id, user_id)
            if project is None:
                raise NotFoundException("Генерация не найдена")
        response = GenerationResponse.model_validate(generation)
        response.output_assets = []
        signed = await refresh_signed_urls(generation.output_json)
        response.video_url = signed.get("video_url")
        response.thumbnail_url = signed.get("thumbnail_url")
        response.preview_url = signed.get("preview_url")
        response.preview_thumbnail_url = signed.get("preview_thumbnail_url")
        return response

    async def list_generations(
        self, project_id: UUID, user_id: UUID, page: int = 1, page_size: int = 20
    ) -> tuple[list[GenerationResponse], int]:
        project = await self.project_repo.get_by_id(project_id, user_id)
        if project is None:
            raise NotFoundException("Проект не найден")
        generations, total = await self.repo.list_by_project(project_id, page, page_size)
        responses = []
        for generation in generations:
            response = GenerationResponse.model_validate(generation)
            signed = await refresh_signed_urls(generation.output_json)
            response.video_url = signed.get("video_url")
            response.thumbnail_url = signed.get("thumbnail_url")
            response.preview_url = signed.get("preview_url")
            response.preview_thumbnail_url = signed.get("preview_thumbnail_url")
            responses.append(response)
        return responses, total

    async def cancel_generation(self, generation_id: UUID, user_id: UUID) -> GenerationResponse:
        generation = await self.repo.get_by_id(generation_id)
        if generation is None:
            raise NotFoundException("Генерация не найдена")
        project = await self.project_repo.get_by_id(generation.project_id, user_id)
        if project is None:
            raise NotFoundException("Генерация не найдена")
        generation.status = "cancelled"
        await self.repo.update(generation)
        job = await self.db.scalar(
            select(GenerationJob).where(GenerationJob.generation_id == generation_id)
        )
        if job is not None and job.status in ("queued", "running"):
            job.status = "cancelled"
        await self.db.commit()

        provider_job_id = (generation.output_json or {}).get("provider_job_id")
        if provider_job_id:
            try:
                adapter = await resolve_video_adapter(self.db)
                await adapter.cancel(provider_job_id)
            except (VideoGenerationError, ValidationException) as exc:
                logger.warning("Could not cancel provider job %s: %s", provider_job_id, exc)
        return GenerationResponse.model_validate(generation)


async def release_generation_reservation(db: AsyncSession, generation: Generation) -> None:
    """Return a reserved free right when generation fails permanently."""
    reservation = (generation.input_json or {}).get("_reservation")
    if not reservation:
        return
    entitlement_id = UUID(str(reservation["entitlement_id"]))
    entitlement = await db.get(Entitlement, entitlement_id)
    if entitlement is not None and entitlement.consumed > 0:
        entitlement.consumed -= 1
    project = await db.get(Project, generation.project_id)
    if project is not None:
        project.paid_rub = reservation.get("previous_paid_rub", 0)
    input_json = dict(generation.input_json or {})
    input_json["_reservation"] = None
    generation.input_json = input_json
    await db.commit()


async def requeue_pending_jobs(db: AsyncSession, limit: int = 100) -> int:
    """Restore jobs committed but never delivered to Redis.

    Safe to repeat: only queued jobs for generations still in `queued` state
    are re-enqueued. Duplicate task delivery is a no-op in the worker.
    """
    jobs = (
        await db.execute(
            select(GenerationJob)
            .join(Generation, Generation.id == GenerationJob.generation_id)
            .where(GenerationJob.status == "queued", Generation.status == "queued")
            .order_by(GenerationJob.created_at.asc())
            .limit(limit)
        )
    ).scalars().all()
    requeued = 0
    for job in jobs:
        try:
            from app.workers.generation_tasks import process_generation_job

            process_generation_job.apply_async(args=[str(job.id)], countdown=1)
            requeued += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("Recovery dispatch failed for job %s: %s", job.id, exc)
    return requeued
