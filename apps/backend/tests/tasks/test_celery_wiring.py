from __future__ import annotations

import pytest

from app.tasks import celery_app
from app.tasks.celery_app import ALL_QUEUES, TASK_MODULES
from app.tasks.pipeline import build_processing_chain

EXPECTED_TASKS = {
    "ping",
    "app.tasks.live_audio.finalize_live_audio",
    "app.tasks.transcription.process_audio",
    "app.tasks.summarization.generate_summary",
    "app.tasks.embedding.build_embeddings",
    "app.tasks.retention.purge_live_audio",
    "app.tasks.sweeper.sweep_pipeline",
    "app.tasks.purge.purge_expired",
    "app.tasks.purge.purge_leftovers",
}


def _app_tasks() -> set[str]:
    celery_app.loader.import_default_modules()
    return {name for name in celery_app.tasks if not name.startswith("celery.")}


def test_worker_registers_every_application_task() -> None:
    # Regression: autodiscover_tasks(["app.tasks"]) looked for app.tasks.tasks and registered nothing.
    assert EXPECTED_TASKS <= _app_tasks()


def test_every_task_module_is_listed() -> None:
    assert {
        "app.tasks.transcription",
        "app.tasks.summarization",
        "app.tasks.embedding",
        "app.tasks.live_audio",
        "app.tasks.ping",
        "app.tasks.retention",
        "app.tasks.sweeper",
        "app.tasks.purge",
    } == set(TASK_MODULES)


@pytest.mark.parametrize("task_name", sorted(EXPECTED_TASKS - {"ping"}))
def test_routed_queue_is_declared_and_consumed(task_name: str) -> None:
    # Regression: tasks were routed to "transcription" while the worker only consumed default,ai,embedding.
    route = celery_app.amqp.router.route({}, task_name)
    assert route["queue"].name in ALL_QUEUES


def test_unrouted_tasks_use_a_declared_default_queue() -> None:
    assert celery_app.conf.task_default_queue in ALL_QUEUES
    assert {q.name for q in celery_app.conf.task_queues} == set(ALL_QUEUES)


def test_pipeline_chain_arguments_match_task_signatures() -> None:
    # Regression: with `.s`, each task's result was prepended to the next task's args (3 args for a 2-arg task).
    celery_app.loader.import_default_modules()
    pipeline = build_processing_chain("m-id", "w-id", "/tmp/a.wav")

    steps = list(pipeline.tasks)
    assert [s.task for s in steps] == [
        "app.tasks.transcription.process_audio",
        "app.tasks.summarization.generate_summary",
        "app.tasks.embedding.build_embeddings",
    ]
    assert steps[0].args == ("m-id", "w-id", "/tmp/a.wav")
    for step in steps[1:]:
        assert step.immutable is True
        assert step.args == ("m-id", "w-id")
    for step in steps:
        # Raises TypeError if the call does not fit the task's real signature.
        celery_app.tasks[step.task].__header__(*step.args)


def test_live_pipeline_assembles_audio_before_transcribing() -> None:
    import uuid

    from app.services.live_audio import assembled_key
    from app.tasks.pipeline import build_live_processing_chain

    meeting, workspace = str(uuid.uuid4()), str(uuid.uuid4())
    celery_app.loader.import_default_modules()
    steps = list(build_live_processing_chain(meeting, workspace).tasks)

    assert [s.task for s in steps] == [
        "app.tasks.live_audio.finalize_live_audio",
        "app.tasks.transcription.process_audio",
        "app.tasks.summarization.generate_summary",
        "app.tasks.embedding.build_embeddings",
    ]
    # process_audio reads the object finalize_live_audio writes.
    assert steps[1].args == (meeting, workspace, assembled_key(uuid.UUID(workspace), uuid.UUID(meeting)))
    assert all(step.immutable for step in steps)
    for step in steps:
        celery_app.tasks[step.task].__header__(*step.args)
