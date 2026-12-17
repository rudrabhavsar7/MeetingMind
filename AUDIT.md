# MeetingMind — Phase 1 Audit

Branch: `enhance/v1` (from `main` @ `20f8b0d`). Audit date: 2026-12-15.
No source files were changed to produce this report. Everything marked **[ran]** was executed;
**[read]** means code inspection only.

Scratch work (relocked deps, patched Dockerfile, throwaway Postgres) lived outside the repo.

## 0. Status (2026-12-17) — start here

Sections 1–10 below are the Phase 1 audit **as written on 2026-12-15**. Most of the core-flow defects
in them are fixed; do not read them as current. All fix PRs target `enhance/v1`, not `main`.

### Merged into `enhance/v1`
| PR | What |
|---|---|
| #25 | Bugs blocking live capture and the console end to end |
| #24 | Authenticated live stream, durable audio handoff, `/end`, pipeline events |
| #31 | `make up`: exit code, port conflicts, loopback dev bind |
| #32 | Raw audio retention for live capture |
| #36 (includes #35) | Celery reliability: retries, idempotency, processing outbox, sweeper (`beat`) |
| #33 | Recording import end to end |

### Open
Check `gh pr list` for the current state. On 2026-12-17 all of these were green and conflict-free.

| PR | What | Note |
|---|---|---|
| #34 | Sample meeting is opt-in outside development | draft |
| #37 | Start offline when the Ollama models are cached | draft |
| #38 | Keep the session across a page reload | ready for review |
| #39 | Retention applies to imported recordings | ready for review |
| this PR | This status section | |
| #1–#3 | Old Copilot PRs (audit §10) | decision still open |

After these merge, `enhance/v1` still has to reach `main`.

### Known gaps
- Imports have no playback or duration (no `MediaObject` row). A file uploaded without `import-complete` is never deleted.
- Retained audio is never expired after `raw_audio_retention_days`.
- Only MP3 import has been tried.
- `AuthGuard` shows its spinner whenever the auth store is loading, so a profile update or password change remounts the page (from reading the code; not tested).
- Some task tests fail on a second run when a Redis is reachable (delivery counters live 24 h). Run them with `MEETINGMIND_REDIS_URL` pointing nowhere, as CI effectively does.
- The CI E2E job is disabled; there is no extension job or image build in CI.
- From §7, still true in code: `/docs` and `/redoc` always on; `POST /api/v1/worker/ping` unauthenticated; the Nginx auth rate limit is on `/auth/`, not `/api/v1/auth/`; the app uses MinIO root credentials.

### Phase 3 — public demo (next; not started)
Plan: a **free Oracle Cloud ARM VM** running the Compose stack, **Groq** for the model calls in a demo
mode, and a **Cloudflare Tunnel** for public HTTPS with no open inbound ports.

Privacy: the product default stays local-only (AGENTS.md, ADR 013). Demo mode is an explicit opt-in that
sends audio or transcripts to Groq, and traffic passes through Cloudflare. Use only synthetic or public
recordings, and say so on the demo's screens.

Work, in order:
1. **ARM first.** Build and start the stack on `linux/arm64`. Nothing has been tried on ARM: check the backend image (PyTorch, faster-whisper, pyannote) and every pinned image, including the MinIO digests.
2. **Provider wiring.** Found by reading the code:
   - `tasks/summarization.py` and `services/ai_deps.py` build `OpenAILLMService` without `llm_base_url`, so they would call api.openai.com even when Groq is configured.
   - `llm_base_url` is shared: with a Groq URL set, the Ollama embedding calls (`tasks/embedding.py`, `api/v1/rag.py`, `services/embedding_deps.py`) would go to Groq too. Embeddings need their own URL.
   - STT has no hosted provider; only faster-whisper and mock exist. Add one if demo mode should transcribe on Groq.
   - Keep embeddings on Ollama `nomic-embed-text` (the column is `vector(768)`) unless a hosted model of the same size is confirmed.
3. **Demo safety:** read-only demo workspace with seeded public data, rate limiting, a usage cap for the Groq key.
4. **Deploy:** `MEETINGMIND_ENV=production`, `MEETINGMIND_PUBLIC_URL` = tunnel hostname (it is baked into the frontend build), then check WebSockets and signed upload/playback URLs through the tunnel.
5. **`DEPLOYMENT.md`** with the steps and the limits found.

To confirm before building: current Oracle free-tier ARM size and capacity in the chosen region; Groq
free-tier rate and file-size limits; Cloudflare's request body limit on the free plan (imports allow 2 GB).

### Phase 4 — after that
Celery reliability is done (#36). Remaining from §9: CI/CD, observability, containers, database
(Alembic check in CI, HNSW vs IVFFlat, backup/restore), load test, RustFS/Garage evaluation, a
least-privilege MinIO account.

### Working on this repo
- Verify on a scratch Compose project (own `COMPOSE_PROJECT_NAME` and remapped `MEETINGMIND_*_PORT`s); remove it and its volumes afterwards.
- End-to-end check: `apps/backend/scripts/e2e_live_capture.py` (clip: the LibriVox Gettysburg Address, see `05-devops/IMPROVEMENTS.md`), plus an MP3 import through the console.
- `docker.md` sections and Compose env blocks are where parallel branches have conflicted: merge `enhance/v1` into the branch, do not rebase.

## 1. Summary

The repo is a good scaffold with solid auth/workspace/CRUD code and clean lint/type/test results,
but **the core product flow does not work end to end**. The chain
`extension → WebSocket → transcribe → summarize → embed → search` breaks in at least six
independent places, and **no one can build the Docker images from a fresh clone**.

| Area | State |
|---|---|
| Backend lint / format / mypy / pytest | Pass (107 tests) — only after bypassing the broken lockfile **[ran]** |
| Frontend lint / tsc / vitest / build | Pass (12 ESLint warnings, 10 unit tests) **[ran]** |
| Extension lint / tsc / build / tests | Pass (27 node:test tests) **[ran]** |
| Alembic upgrade → downgrade base → upgrade on pgvector/pg16 | Clean **[ran]**, but `alembic check` reports model/migration drift |
| `docker build` backend | **Fails** (stale `poetry.lock`) **[ran]** |
| `docker build` frontend | **Fails** (`npm ci` on Node 20 / npm 10 rejects npm-11 lockfile) **[ran]** |
| Backend CI workflow | Will fail (stale lock; `cache: poetry` before Poetry is installed) **[read]** |
| Celery pipeline | **Non-functional** (see §4) **[ran/read]** |
| Open PRs (#1, #2, #3) | All empty (0 files changed) |

## 2. What works vs. what is scaffolded

**Works (verified by tests/builds, not by a live flow):** FastAPI app factory, request-ID/timing
middleware, settings validation (JWT secret rejection in staging/prod), bootstrap/invite/login/refresh/
reset auth, workspace RBAC dependency, meeting list/detail/soft-delete, action items/decisions/summary
CRUD endpoints, markdown export, transcript keyword search, 20-table schema with HNSW index,
Next.js console pages (17 routes), extension build with capture lifecycle unit tests.

**Scaffolded / broken:** everything that has to cross a process boundary — live streaming, Celery
tasks, pipeline events, audio storage, RAG over real embeddings. Details in §4.

## 3. PRD feature status

Status is from code reading plus the checks above; nothing here was exercised through a live
browser/extension session. "Done" = implemented and plausibly working in isolation.

| Feature (feature-matrix §) | Status | Evidence |
|---|---|---|
| Owner bootstrap, invitations, login, refresh, reset, RBAC | Done | `app/api/v1/auth.py`, `app/services/auth.py`, `app/api/dependencies.py`, `tests/api/test_auth.py` (698 lines) |
| Password-reset email | Partial | SMTP notifier exists, disabled by default (`services/notifications.py`) |
| Profile management | Done (read) | `api/v1/users.py`, `frontend/app/(app)/settings/profile` |
| Chrome extension capture (Meet) | Partial | MV3 build + lifecycle tests pass; server side of the stream is a stub (§4.4); never run against real Meet |
| Meeting context sync | Partial | `/live` endpoint stores source fields; `stream_url` is hardcoded `wss://host/...` (`meetings.py:~390`) |
| Recording import | Partial | Presigned PUT + `import-complete` exist; `import-complete` dispatches the task with the wrong arguments (§4.2) |
| Standalone web capture | Partial | `frontend/app/(app)/meetings/new/page.tsx` exists (patched by `patch_page.py`); same broken backend path |
| Local transcription (faster-whisper) | Partial | `services/transcription.py` implemented; unreachable because of task bugs; mock is default (`use_mock_ai=True`) |
| Diarization (pyannote) | Partial | Implemented; speaker matching in the task is naive (first overlapping segment); needs HF token; no off-switch flag |
| Speaker rename | Done (read) | endpoint in `meetings.py`/`transcript.py`, frontend wiring |
| Audio playback | Partial | media URL endpoint exists; the live path never uploads audio to MinIO so there is nothing to play |
| Executive summary, action items, decisions | Partial | Ollama/OpenAI/Mock services exist (`services/ai.py`); task is never reachable in the chain; no transcript citations are produced even though AGENTS.md requires them |
| Keyword search | Done (read) | `services/transcript.py`, `api/v1/transcript.py` |
| RAG semantic search + citations | Partial | `api/v1/rag.py`, `services/embedding.py`; embeddings are never built because of the chain bug; default provider is `mock` |
| Markdown export | Done (read) | `meeting_actions.py` / `meetings.py` |
| Real-time pipeline events (WS) | Missing in practice | handler is broken and nothing publishes (§4.5) |
| Live (partial) transcripts during meeting | Missing | processing is batch after disconnect only |
| Retention/cleanup + reconciliation jobs (`background-jobs.md` §3) | Missing | no Celery Beat, no such tasks |
| Zoom/Teams, PDF export, webhooks, Slack/Jira | Out of v1 scope per feature matrix | — |

## 4. Defects in the core flow (each is a hard blocker)

### 4.1 Worker registers zero tasks **[ran]**
`celery_app.autodiscover_tasks(["app.tasks"])` looks for a module named `app.tasks.tasks`, which
doesn't exist. I loaded the app the way `celery -A app.tasks worker` does and listed registered
tasks: the list is **empty** (not even `ping`). Every dispatched job would be rejected as an
unregistered task. (`app/tasks/celery_app.py:29`)

### 4.2 Wrong task arguments **[read]**
- `import_complete` calls `process_audio.delay(meeting_id, workspace_id)` but the task requires a
  third `file_path` argument (`meetings.py:342` vs `tasks/transcription.py:12`). It also never passes
  the MinIO object key, and the task reads from a local file path rather than object storage.
- The live-stream chain `process_audio.s(...) | generate_summary.s(...) | build_embeddings.s(...)`
  (`meetings.py:~508`) is wrong: Celery prepends each task's return value to the next task's
  arguments, so `generate_summary` is invoked with 3 args instead of 2, and `build_embeddings` the
  same. Needs `.si()` (immutable signatures) or changed signatures.

### 4.3 Queue mismatch **[read]**
Routes send to queues `transcription` and `ai` (`celery_app.py`), while the Compose worker consumes
`default,ai,embedding`. Nothing consumes `transcription`. There is no `task_default_queue` set.

### 4.4 Live audio path **[read]**
- `stream_token` is the literal string `"mock-stream-token-<id>"` and is **never validated**; the
  WebSocket `/stream` endpoint has no authentication or workspace check (`meetings.py:424`).
- All audio is buffered in API process memory until disconnect (≈115 MB/hour at 16 kHz mono 16-bit;
  an 8-hour session is ≈0.9 GB per connection), and is lost if the API restarts mid-meeting.
- The WAV is written to `app/uploads/stream/` inside the **API container**; the worker is a different
  container with no shared volume, so it can't read it. It is not uploaded to MinIO.
- `stream_url` is the placeholder `wss://host/...`.

### 4.5 Pipeline events **[read]**
The handler uses `InMemoryPipelineBroadcaster`, which is **process-local**: events published by a
Celery worker (a separate process) can never reach an API WebSocket. In any case nothing calls
`publish()` anywhere, so no event is ever sent. The `/pipeline-events` socket is also
unauthenticated. *(Correction: an earlier draft of this report claimed the handler called
`.get()` on a Redis `PubSub` object and crashed. That is true only of the unused Redis class; the
live code path uses the in-memory broadcaster, so the real defect is the process boundary.)*

### 4.6 Task logic **[read]**
- Not idempotent: a retry re-inserts all transcript segments/participants/action items.
- On error the task sets `PROCESSING_FAILED`, then calls `self.retry`, so status flaps and the
  final-failure state is not distinguished from "retrying".
- `asyncio.get_event_loop().run_until_complete(...)`: deprecated since 3.12 and an error on 3.14;
  a shared async engine across loops is also fragile in prefork workers.
- No `soft_time_limit`/`time_limit`, no backoff/jitter, no dead-letter handling, no Beat.
- `TranscriptChunk` falls back to a random UUID for missing segment IDs (`embedding.py`) — would
  violate the FK/citation integrity.

### 4.7 Schema drift **[ran]**
`alembic check` after a clean upgrade: `Detected added column 'transcript_segments.deleted_at'`.
The model has a column no migration creates, so any query touching it fails on a real database.
`tests/db/test_migrations.py` only greps migration text and checks the head revision string; it
never runs a migration.

### 4.8 Found while fixing (not in the first pass)
- **`import pyannote.audio` fails** in the locked environment (`torchaudio` has no
  `AudioMetaData`; pyannote-audio 3.x needs torchaudio < 2.9). Diarization could never load.
- **The extension's Stop button calls `POST .../meetings/{id}/end`, which does not exist** (404).
- **The extension authenticates `/live` and `/stream-token` with an opaque extension-session token**,
  but `get_current_user` only accepts JWTs, so a capture can never start.
- **The pinned `minio/minio:RELEASE.2024-12-18T13-15-44Z` image cannot be pulled** (Docker Hub:
  repository not found; Quay: 401). `docker compose up` fails at the MinIO service for everyone.
  Other pinned images (`ollama/ollama:0.5.4`, `pgvector/pgvector:pg16`, `redis:7-alpine`,
  `nginx:1.27-alpine`) are pullable.
- `MockSTTService.transcribe_batch` returns `[]`, so with the default `use_mock_ai=true` the whole
  pipeline produces an empty transcript and an empty summary.

## 5. Infrastructure review

### Dockerfiles
- **Backend** (`apps/backend/Dockerfile`): multi-stage, non-root `appuser`, `HEALTHCHECK` present —
  good bones. But: build fails (stale lock); Python 3.11 while CI/local use 3.12; one image for
  API/worker/migrate (spec allows it, task asks for separate images later); `pyannote-audio` pulls
  PyTorch, so the image will be multi-GB with the CUDA wheels; no BuildKit cache mounts;
  `--workers 2` baked in the CMD.
- **Frontend**: multi-stage, standalone output, non-root user (uid 1001). Build fails on `node:20`
  (lockfile written by npm 11). `NEXT_PUBLIC_API_BASE_URL` is read at build time but never passed
  as a build arg, so the container bakes in `http://localhost:8000`.
- No Dockerfile for Nginx/Ollama (use stock images — fine).

### Compose
- `docker-compose.yml` exists (contrary to the README, which still says it doesn't): nginx, frontend,
  api, worker, postgres, redis, minio, ollama, healthchecks, named volumes, one internal network.
- Missing: **migration step** (README says run manually), **seed**, **MinIO bucket creation**,
  **worker healthcheck**, **Celery Beat**, resource limits, `.env` for `MEETINGMIND_DATABASE_URL`
  (it requires a full URL separate from `POSTGRES_*`, easy to get wrong; no default).
- `${MEETINGMIND_DATABASE_URL}` has no `:?` guard → blank URL on a missing var.
- The MinIO healthcheck uses `mc ready local`; this works only if `mc` alias `local` exists in the
  image — **unverified**, likely to leave the container `unhealthy` **[read]**.
- The Ollama healthcheck uses `curl`, which the `ollama/ollama` image may not ship **[read]**. No
  model pull is automated, so LLM/embedding calls fail on first use.
- Nginx has `/api/` and `/auth/` blocks, but the API's real auth path is `/api/v1/auth/...`, so the
  stricter `api_auth` rate-limit zone (`location /auth/`) never applies. The WS regexes are fine.
  `client_max_body_size 1m` plus 120 s timeouts on `/api/`.
- `docker-compose.override.yml` is loaded automatically, so a plain `docker compose up` is the *dev*
  profile: hardcoded `minioadmin/minioadmin` creds, host ports 5432/6379/9000/9001/11434/8000 on
  loopback (will collide with anything already bound), and source mounts. `make up` has no separate
  production target.
- `README`/`CONTRIBUTING` still describe the Compose bundle as incomplete.

### Celery
Settings: JSON serializer, `acks_late`, `prefetch=1`, `track_started`. Missing: queue declarations,
`task_default_queue`, `reject_on_worker_lost`, time limits, `task_acks_on_failure_or_timeout` policy,
visibility timeout for Redis, retry backoff/jitter, DLQ, graceful-shutdown config, Flower/metrics,
result expiry (Redis is used as both broker and result backend with `allkeys-lru` — **eviction can
silently drop queued tasks**). Redis in Compose has AOF on but `maxmemory-policy allkeys-lru` is the
wrong policy for a broker (`noeviction` is recommended).

### Alembic / pgvector
- Two migrations; up/down/up is clean on pg16 + pgvector **[ran]**; head matches the test constant.
- Drift: `transcript_segments.deleted_at` (§4.7). Initial migration creates 20 tables.
- Index: `ix_transcript_chunks_embedding_hnsw` using `hnsw (embedding vector_cosine_ops)` with
  default `m`/`ef_construction`. Dimension fixed at 768 in both model and migration; config allows
  `embedding_dimensions` to vary, which would fail at insert if changed.
- The extension `CREATE EXTENSION vector` is presumably in the initial migration (it applied cleanly).

### CI (`.github/workflows/ci.yml`)
- Jobs: backend, frontend, e2e. **No extension job**, though CONTRIBUTING lists three required checks
  with different names ("Backend (Ruff · MyPy · pytest)") than the real job names.
- `actions/setup-python` with `cache: poetry` runs before Poetry is installed → job error.
- Poetry install uses the stale lock → fails. Frontend `npm ci` on Node 20 likely fails like the
  Docker build (npm 10 vs npm-11 lockfile) **[ran in Docker; CI not run]**.
- `e2e` job: `sleep: 10` is not a valid step key; backend runs on SQLite with no migrations while the
  models use pgvector/UUID/ARRAY types; `MEETINGMIND_USE_MOCK_AI`/`SECRET_KEY` don't match the
  `Settings` fields; Playwright config has to match; no Postgres or Redis health wait.
- No migration check, no image build, no Trivy/dependency/secret scanning, no deploy, no caching of
  Docker layers, no extension tests (`npm test` in extension never runs in CI).
- MyPy runs with `--strict` but `pyproject` disables several error codes (`no-untyped-def`,
  `no-any-return`, …), so "strict" is weaker than advertised.

### Config & secrets
- Settings use `MEETINGMIND_` prefix; the root `.env.example` mixes unprefixed names
  (`POSTGRES_*`, `MINIO_ROOT_*`, `EXTERNAL_AI_ENABLED`, `TELEMETRY_ENABLED`, `OPENAI_API_KEY`) that
  the backend does not read. **Not documented / not in `.env.example`**: `STORAGE_ACCESS_KEY`,
  `STORAGE_SECRET_KEY`, `USE_MOCK_AI`, `STT_*`, `DIARIZATION_*`, `LLM_*`, `EMBEDDING_*`,
  `MEETINGMIND_DATABASE_URL` (Compose needs it). Without storage keys, presigned URLs are signed
  with no credentials and will be rejected by MinIO.
- `.env` files are gitignored; no secrets found in the tracked tree or in a pickaxe search of history
  for common key patterns (`sk-…`, `AKIA…`, Supabase URLs with passwords).
- Defaults of concern: `jwt_secret="change-me"` (rejected only when `env` is staging/production),
  `use_mock_ai=True`, `debug` follows `.env`.

## 6. Broken builds, tests, dead code

| Item | Detail |
|---|---|
| `poetry install` / backend Docker build | Fails: *pyproject.toml changed significantly since poetry.lock was last generated*. A scratch `poetry lock` resolves cleanly (not committed). |
| Frontend Docker build | Fails at `npm ci` (picomatch 2.3.2 missing from lock under npm 10) |
| Frontend lint | 0 errors, 12 warnings (`extension-capture-smoke.mjs`, `public/audio-processor.js`, …) |
| Test gaps | No tests for any Celery task, the WebSocket stream, pipeline events, storage service, or RAG against a database. `test_worker.py` mocks `ping`. DB tests don't touch a database. Frontend has 10 unit tests; Playwright specs exist (`e2e/*.spec.ts`) but CI cannot run them as configured. |
| `patch_page.py` | One-off script that string-patches `meetings/new/page.tsx` using a hardcoded Windows path (`u:\MeetingMind\...`). Dead. Candidate for deletion (needs your OK). |
| `apps/backend/generate_ppt.py` | Generates a slide deck with python-pptx (not a dependency). Dead. |
| `apps/backend/scripts/test_res.py` | 8-line scratch script (named like a test). Dead. |
| `apps/frontend/extension-capture-smoke.mjs` | Manual smoke script, lint warnings; keep or move to `scripts/`. |
| Stale docs | README ("Compose not complete", "Next.js 15" — repo uses Next 16.2), CONTRIBUTING, `docs 05-devops/docker.md §1`. Docs live in numbered root folders (`05-devops/`), not `docs/05-devops/`; I'll put `IMPROVEMENTS.md` in `05-devops/` unless you prefer otherwise. |

## 7. Security findings

| Sev | Finding |
|---|---|
| High | `/workspaces/{id}/meetings/{id}/stream` WebSocket: **no authentication**, stream token is a fake constant that is never checked (`meetings.py:375,412,424`). |
| High | `/pipeline-events` WebSocket: unauthenticated (and broken). |
| High | `POST /api/v1/worker/ping` is unauthenticated and enqueues a task: free queue abuse. |
| Medium | Compose dev override ships `minioadmin/minioadmin`; since the override is auto-loaded by `docker compose up`, a "production" bring-up silently uses default MinIO creds. |
| Medium | Redis broker with `allkeys-lru`: queued tasks can be evicted under memory pressure (integrity, not confidentiality). |
| Medium | CORS: `chrome-extension://*` in `.env.example` is not a valid wildcard for Starlette's `CORSMiddleware` (exact string match), so extension origins won't match unless the real ID is listed. Credentials + explicit origins is otherwise the right approach. |
| Medium | Extension manifest: `host_permissions` includes `http://localhost/*`; `optional_host_permissions` allows `https://*/*` (any site) — broad; content script limited to `meet.google.com`. No `content_security_policy` override. `tabCapture`+`offscreen`+`activeTab`+`storage`+`sidePanel` are all justified by the feature. |
| Medium | `/docs` and `/redoc` are always enabled (`main.py`), including in production; Nginx comment says "blocked in production" but it isn't. |
| Medium | No API-level rate limiting; Nginx zones exist but the auth zone doesn't match real paths (§5). |
| Low | Refresh cookie `secure` only when `env == "production"` (not staging). `samesite=strict` is good. |
| Low | `/health` is shallow: no DB/Redis/MinIO checks, so the Compose healthcheck can't detect a broken dependency. |
| Low | Raw meeting audio buffered unencrypted on API local disk, never cleaned up. |
| Info | Containers: backend and frontend images run as non-root (uid 1000/1001) **[read]**; nginx, postgres, redis, minio, ollama run stock images (nginx master runs as root by design). No `read_only`, `cap_drop`, `no-new-privileges`, or resource limits in Compose. |
| Info | No hardcoded real secrets found in tracked files. Test-only passwords exist in `scripts/smoke_real_auth.py`. |

## 8. What blocks `docker compose up` from giving a working app

In order of discovery:
1. Backend image build fails: stale `poetry.lock`.
2. Frontend image build fails: npm-11 lockfile vs `node:20`.
3. No `.env` workflow that produces a valid `MEETINGMIND_DATABASE_URL`, storage keys, bucket.
4. No migration step runs; DB is empty (API would 500 on first query).
5. No MinIO bucket creation; no seed data; no initial owner (bootstrap must be done through the API).
6. Worker registers no tasks and listens on the wrong queues (§4.1, §4.3).
7. Ollama has no model pulled; default AI is mock anyway.
8. Frontend bakes in `localhost:8000` for the API; behind Nginx on a different host/port this breaks.
9. The flow bugs in §4.

*(Full-stack run result with items 1–2 patched in a scratch copy: see "Runtime evidence" below.)*

## 9. Proposed plan (needs your approval before I change anything)

Ordered by dependency and by your resume priorities (infra → reliability → observability). Items
touching teammates' code are flagged **[ask]**.

**Phase 2 — Make it run** (commits, one logical change each)
1. Regenerate `poetry.lock`; fix frontend lockfile/Node version (use Node 22+/npm 11); fix CI cache step. Verify image builds.
2. Fix Celery wiring (task discovery, default queue + declared queues, correct `.si()` chain, correct `import_complete` args). Mine to own: it is the worker setup you built. Add unit tests including failure/retry.
3. Fix the audio handoff: store streamed audio chunks to MinIO (or a shared volume) and pass the object key to the worker. **[ask]** touches the WebSocket code in `meetings.py`.
4. Real stream-token issue/validation (short-lived signed token) and auth on both WebSockets. **[ask]**
5. Fix pipeline events: publish from tasks over Redis pub/sub, fix the subscriber. **[ask]**
6. Add the missing Alembic migration for `transcript_segments.deleted_at`; add a real up/down/up test.
7. Compose: migrate one-shot service, MinIO bucket init, seed script, worker healthcheck, deep `/health`, drop the auto-loaded insecure override, `make up`/`make up-cpu`; complete `.env.example` with every variable documented.
8. CPU path: `STT_MODEL_SIZE=tiny/base`, `DIARIZATION_ENABLED=false` flag, mock/Ollama small model.
9. End-to-end proof: a scripted client that plays a WAV through the real WebSocket protocol and asserts transcript → summary → chunks → search.

**Phase 3 — Demo mode**: provider interfaces for STT / LLM / embeddings (LLM and embeddings already
have Ollama/OpenAI/Mock; STT needs one), read-only demo workspace + seed, rate limiting + usage cap,
DEPLOYMENT.md. Host recommendation will come with tradeoffs when we get there (leaning Fly.io or
Render for API+worker, Neon for Postgres+pgvector, Upstash Redis, Cloudflare R2 for storage, Vercel
frontend); I'll lay out the free-tier limits before you decide.

**Phase 4** — as you ordered: Celery reliability → CI/CD → observability first, then containers,
DB (Alembic CI check, HNSW vs IVFFlat benchmark, backup/restore), load test. Every number will
come with its command.

**Phase 4 additions (approved):**
- *Celery reliability* also includes a **reconciliation job**: a periodic task (Celery beat) that closes meetings stuck in `recording` with no new audio parts for N minutes (configurable), marking them `failed`/`ended` and queuing finalisation if audio exists.
- *Object storage*: **evaluate RustFS and Garage** as maintained MinIO replacements (upstream MinIO community stopped publishing images and archived its repo; we run a digest-pinned Chainguard build meanwhile). Deliverable: a backend-agnostic S3 compatibility test (put/get, multipart, presigned URLs, healthcheck) runnable against any endpoint via env, plus a short comparison in `05-devops/IMPROVEMENTS.md`.
- *Security follow-up*: replace MinIO root credentials in the app with a least-privilege service account scoped to the bucket.

**Baseline measurements** (will be recorded in `05-devops/IMPROVEMENTS.md` before changes):
backend CI time, image sizes, build time, task failure behavior. I recorded one real baseline so
far: frontend image (scratch-patched) = 325 MB. The unpatched images **cannot be built at all**.

## 10. Decisions I need from you
1. Approve Phase 2 order above, and confirm I may edit the teammate-owned WebSocket / pipeline-event / stream-token code (§4.4–4.5), or whether you'd rather propose them as a separate PR for teammates.
2. OK to delete dead files (`patch_page.py`, `generate_ppt.py`, `scripts/test_res.py`)? (I won't delete anything without a yes.)
3. OK to close the three empty PRs (#1–#3)? I'll leave them untouched until you say.
4. Node version: move CI/Docker to Node 22 (npm 11 compatible) instead of regenerating the lockfile with npm 10?
5. Where should IMPROVEMENTS.md live: `05-devops/IMPROVEMENTS.md` (matches the repo) vs `docs/05-devops/`?
6. Demo-hosting budget constraint (strictly free, or ~$5–10/month acceptable)?

## Runtime evidence

Commands run during the audit and what they showed (all on this laptop, scratch copies, nothing
committed from them):

| Check | Result |
|---|---|
| `poetry install` (committed state) | fails: lock out of sync with `pyproject.toml` |
| `docker build apps/backend` (committed state) | fails after 42 s at `poetry export` |
| `docker build apps/frontend` (committed state) | fails after 3.2 s at `npm ci` |
| Backend image after relock only | builds; **11.0 GB**, torch `2.15.0+cu132`, `import pyannote.audio` fails |
| Celery tasks registered by `celery -A app.tasks worker` | `[]` |
| Alembic up/down/up on pgvector/pg16 | clean; `alembic check` reports `transcript_segments.deleted_at` drift |
| Pull of the pinned MinIO image | `pull access denied` / `401 Unauthorized` |

A full `docker compose up` of the whole stack has **not** been run yet; that is the Phase 2 goal.
The first full bring-up has to wait for a replacement MinIO image (decision pending).
