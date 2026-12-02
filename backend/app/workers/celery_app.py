from celery import Celery
from celery.signals import worker_ready

from app.core.config import settings

celery_app = Celery(
    "daragent",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "process-scheduled-deliveries-every-minute": {
            "task": "app.workers.delivery_tasks.process_scheduled_deliveries",
            "schedule": 60.0,
        },
        "friday-bonus-every-friday": {
            "task": "app.workers.bonus_tasks.friday_bonus",
            "schedule": 604800.0,
        },
        "recover-generation-jobs-every-minute": {
            "task": "app.workers.generation_tasks.requeue_generation_jobs",
            "schedule": 60.0,
        },
    },
)

celery_app.autodiscover_tasks(["app.workers"])


@worker_ready.connect
def recover_jobs_on_startup(**kwargs):  # noqa: ANN003, ARG001
    """Re-enqueue jobs committed before a Redis outage or worker crash."""
    celery_app.send_task("app.workers.generation_tasks.requeue_generation_jobs")
