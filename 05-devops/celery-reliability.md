---
title: Celery reliability baseline
status: measured before and after the fixes
---

# Celery reliability baseline (2026-12-16)

Measured before any change, on a local merge of `enhance/v1` with #24, #25, #31, #32, #33 and #34:
CPU only, Whisper `base`, `llama3.2:1b`, worker concurrency 2, Redis broker, one run each.

Baseline meeting (60 s clip): 8 segments, 1 summary, 2 action items, 2 decisions, 1 chunk, `completed`.

## Results

Same scenarios, same meeting setup, one run each, before and after the fixes.

| # | Scenario | Before | After |
|---|---|---|---|
| 1a | `process_audio` delivered again | segments 8 → 16; `completed` → `analyzing`, stuck | skipped (`already_completed`); 8 segments, `completed` |
| 1b | `build_embeddings` delivered again | `IntegrityError` | succeeded; still 1 chunk |
| 1c | `generate_summary` delivered again | second summary; items 2 → 4, decisions 2 → 4; `failed` in between | same task: skipped, nothing added. A new regenerate: version 2 current, version 1 kept |
| 2 | Audio object missing | `failed` at once, 4 attempts, clients told at 182 s | 1 attempt; failed in the same second it was received |
| 3 | Ollama down during `build_embeddings` | no retry; `completed` with 0 chunks | retried after 10 s, 0 s, 91 s while down 60 s; `analyzing` until it succeeded, then `completed` with 1 chunk |
| 4 | Worker child killed during `generate_summary` | task lost; stuck `analyzing` | redelivered within 1 s; succeeded |
| 5 | Worker container killed during `generate_summary` | not redelivered after 150 s; stuck | redelivered and succeeded 415 s after the kill, **with the visibility timeout lowered to 360 s** |
| 6 | Redis down during `POST .../end` | 500, then stuck for good | 200; the sweeper queued it; `completed` 166 s after Redis returned, without a second `/end` |
| 7 | Capture abandoned (not measured before: stayed `recording`) | | ended and `completed` 188 s after its last audio part, **with the idle timeout lowered to 120 s** |
| 8 | Silent recording (not measured before) | | `failed` with `EMPTY_TRANSCRIPT` 2 s after `/end`; no summary generated |

With default settings, case 5 takes up to about three hours (`visibility_timeout` 10800 s), and case 7
about 30 minutes of silence plus processing. Neither default wait was measured. See
[RUNBOOK.md](RUNBOOK.md) for the tradeoff.

Before the fixes: `acks_late=True`; `task_reject_on_worker_lost`, `task_time_limit`,
`task_soft_time_limit` and `visibility_timeout` unset. The settings used now are in
[docker.md](docker.md), "Retries and recovery".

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

## What changed, and what is left

- Rerunning transcription or embeddings replaces their rows under a row lock; a transcript that a summary cites is left alone.
- Regenerating adds a summary version and makes it current. Earlier versions are kept, superseded model action items and decisions are hidden with `deleted_at`, and whatever a user wrote or changed stays. The task id keeps a redelivery from adding twice.
- One base task retries with exponential backoff and jitter, and records a failure only when it is final.
- A meeting is `completed` only after its chunks are stored; with nothing transcribed it fails with `EMPTY_TRANSCRIPT`, which the console explains.
- Tasks lost to a crash are redelivered, at most 3 starts per attempt.
- The processing request is saved in Postgres before queueing; a sweeper (`beat`, every 60 s) queues, restarts and closes.

Not covered:

- A capture paused longer than the idle timeout is treated as abandoned: pause is not recorded on the server.
- Full jitter can pick a delay near zero, so a long outage may use up the retries sooner than the average of about 8 minutes.
- A purge that gave up is not retried by the sweeper: doing so would delete audio recorded before retention was enforced.
- `summaries/regenerate` still answers 500 while Redis is down (nothing is lost; the call can be repeated).
