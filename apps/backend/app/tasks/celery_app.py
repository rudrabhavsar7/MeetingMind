from celery import Celery
from kombu import Queue

from app.core.config import get_settings

settings = get_settings()

# Every module that defines tasks must be listed here. Celery's autodiscover looks for a
# module literally named ``tasks`` inside each package, which this project does not have,
# so relying on it leaves the worker with zero registered tasks.
TASK_MODULES = [
    "app.tasks.ping",
    "app.tasks.live_audio",
    "app.tasks.transcription",
    "app.tasks.summarization",
    "app.tasks.embedding",
    "app.tasks.retention",
    "app.tasks.sweeper",
    "app.tasks.purge",
]

DEFAULT_QUEUE = "default"
TRANSCRIPTION_QUEUE = "transcription"
AI_QUEUE = "ai"
EMBEDDING_QUEUE = "embedding"

# The worker must consume every queue a task can be routed to (see docker-compose.yml).
ALL_QUEUES = [DEFAULT_QUEUE, TRANSCRIPTION_QUEUE, AI_QUEUE, EMBEDDING_QUEUE]

celery_app = Celery(
    "meetingmind",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=TASK_MODULES,
)

visibility_timeout = max(settings.task_visibility_timeout_seconds, settings.task_time_limit_seconds + 60)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    # A worker process killed mid-task (crash, out of memory) gives the task back instead of dropping it.
    task_reject_on_worker_lost=True,
    task_time_limit=settings.task_time_limit_seconds,
    task_soft_time_limit=max(settings.task_time_limit_seconds - 60, 1),
    broker_transport_options={"visibility_timeout": visibility_timeout},
    result_backend_transport_options={"visibility_timeout": visibility_timeout},
    worker_prefetch_multiplier=1,
    task_default_queue=DEFAULT_QUEUE,
    beat_schedule={
        "sweep-pipeline": {
            "task": "app.tasks.sweeper.sweep_pipeline",
            "schedule": settings.sweep_interval_seconds,
            "options": {"expires": settings.sweep_interval_seconds},  # a backlog of sweeps is useless
        },
        "purge-expired": {
            "task": "app.tasks.purge.purge_expired",
            "schedule": settings.purge_interval_seconds,
            "options": {"expires": settings.purge_interval_seconds},
        },
    },
    task_queues=[Queue(name) for name in ALL_QUEUES],
    task_routes={
        "app.tasks.live_audio.*": {"queue": TRANSCRIPTION_QUEUE},
        "app.tasks.transcription.*": {"queue": TRANSCRIPTION_QUEUE},
        "app.tasks.summarization.*": {"queue": AI_QUEUE},
        "app.tasks.embedding.*": {"queue": EMBEDDING_QUEUE},
    },
)
