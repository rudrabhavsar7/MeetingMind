---
title: Celery reliability baseline
status: measured, no code changed
---

# Celery reliability baseline (2026-12-16)

Measured before any change, on a local merge of `enhance/v1` with #24, #25, #31, #32, #33 and #34:
CPU only, Whisper `base`, `llama3.2:1b`, worker concurrency 2, Redis broker, one run each.

Baseline meeting (60 s clip): 8 segments, 1 summary, 2 action items, 2 decisions, 1 chunk, `completed`.

## Results

| # | Scenario | What happened |
|---|---|---|
| 1a | `process_audio` delivered again | segments 8 → 16; status went from `completed` back to `analyzing` and stayed |
| 1b | `build_embeddings` delivered again | `IntegrityError`, data unchanged |
| 1c | `generate_summary` delivered again (over the doubled transcript) | model returned invalid JSON, meeting `failed`; a later retry succeeded: 2 summaries, 4 action items, 4 decisions, `completed` with `last_error_code=SUMMARIZATION_FAILED` still set |
| 2 | Audio object missing (permanent failure) | database `failed` at once; 4 attempts, 60 s apart; `meeting_failed` sent to clients at 182 s |
| 3 | Ollama down during `build_embeddings` | no retry; 0 chunks; meeting stays `completed`, so it is silently unsearchable |
| 4 | Worker child killed (`SIGKILL`) during `generate_summary` | `WorkerLostError`, task acknowledged and lost; meeting `analyzing` after 120 s |
| 5 | Worker container killed during `generate_summary` | task left unacknowledged; not redelivered 150 s after restart; meeting `analyzing` |
| 6 | Redis down during `POST .../end` | 500, but the meeting was already `transcribing`; the repeat call returned 200 and queued nothing; stuck |

Configuration at the time: `acks_late=True`; `task_reject_on_worker_lost`, `task_time_limit`,
`task_soft_time_limit` and `visibility_timeout` unset (the Redis transport default is 3600 s, so
case 5 should redeliver after about an hour; that wait was not measured).

## How to reproduce

On a scratch stack only: these commands damage the meeting they are run on. `M` is a completed
meeting id, `W` its workspace id.

```bash
# 1: deliver a task again
docker compose exec -T api python -c "from app.tasks.transcription import process_audio as t; t.delay('$M','$W','workspaces/$W/meetings/$M/live/audio.wav')"
docker compose exec -T api python -c "from app.tasks.summarization import generate_summary as t; t.delay('$M','$W')"
# 2: same call as 1 with an object key that does not exist
# 3: docker compose stop ollama, delete the meeting's transcript_chunks, then build_embeddings.delay
# 4: queue generate_summary, wait 6 s, SIGKILL the Celery child processes inside the worker container
# 5: queue generate_summary, wait 6 s, then
docker compose kill worker && docker compose up -d --no-deps worker
docker compose exec -T redis redis-cli hlen unacked
# 6: create a live meeting, docker compose stop redis, call /end, start redis, call /end again
```

## Proposed order of work

1. **Idempotent tasks** (1a-1c): replace a meeting's derived rows instead of appending, and ignore a task for a stage that already finished. Redelivery is unsafe until this is done, so it comes first.
2. **Truthful status** (2, 1c): mark `failed` only when retries are exhausted; clear `last_error_*` on success.
3. **Embedding retries** (3).
4. **Lost work** (4, 5): `task_reject_on_worker_lost`, soft and hard time limits, and a `visibility_timeout` longer than the longest hard limit.
5. **`/end` without a broker** (6): queue before changing status, or restore it when queueing fails.
6. **Reconciliation job** (approved in the audit): close meetings stuck in `recording`, `transcribing` or `analyzing`, and re-run audio purges that gave up.
