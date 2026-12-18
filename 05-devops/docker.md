---
Title: MeetingMind — DevOps: Docker Configuration
Version: 2.0.0
Status: Approved
Owner: Lead DevOps Engineer
Last Updated: 2026-07-11
Dependencies: 05-devops/infrastructure.md, 02-engineering/deployment.md
---

# MeetingMind DevOps: Docker Configuration

## 1. Repository Reality

The application scaffolds live under `apps/backend`, `apps/frontend`, and `apps/extension`. A complete production `docker-compose.yml` and production Dockerfiles are not yet present. This document defines their acceptance contract; it is not a runnable Compose example.

## 2. Target Build Artifacts

- `apps/backend/Dockerfile`: multi-stage Python 3.11/3.12 image using the committed Poetry lockfile, FFmpeg/runtime libraries, the existing `app` package, and a non-root runtime user. The same immutable image may run API, migrations, and worker commands.
- `apps/frontend/Dockerfile`: multi-stage Node build using `npm ci` and Next.js standalone output, with telemetry disabled by default and a non-root runtime user.
- `apps/extension`: deterministic production build packaged separately; it is not served as a privileged part of the Compose network.
- Root Compose production profile and a development override/profile.

Do not copy a nonexistent `src` backend package or install from an untracked `requirements.txt`; the current backend source is `apps/backend/app` and dependencies are defined by `pyproject.toml`/`poetry.lock`.

## 3. Compose Services and Networks

The production profile includes `nginx`, `frontend`, `api`, `worker`, `postgres`, `redis`, `minio`, `ollama`, and any explicitly separated local STT/diarization worker. Only Nginx publishes public ports. Internal health checks and dependency readiness are required; startup order alone is not readiness.

Persistent named volumes cover PostgreSQL, MinIO, and model data. Temporary processing storage is bounded and cleaned. Application containers run non-root, drop unnecessary capabilities, use read-only filesystems where practical, and receive secrets/configuration at runtime.

## 4. Development Profile

The development override publishes every port, Nginx included, on loopback only; the base file alone publishes Nginx on all interfaces. `make up` first lists every busy host port (`scripts/check-ports.py`), then starts the stack. Development may publish database/Redis/MinIO ports to loopback only, mount source code, and use reload commands. It uses disposable data and safe placeholder secrets. Production must never use reload servers, bind internal services publicly, mount the source tree, or contain default passwords.

## 5. Image and Runtime Rules

- Pin base images and production service images to reviewed versions/digests; avoid floating `latest` tags.
- Build reproducibly from lockfiles and emit an SBOM/checksum with releases.
- Do not bake `.env`, credentials, models with unverified licenses, or user data into images.
- Emit structured logs to stdout/stderr and configure rotation at the Docker/host layer.
- Provide health checks for Nginx, frontend, API, PostgreSQL, Redis, MinIO, and local model readiness.
- Apply CPU/memory limits and GPU reservations based on measured capacity; prevent one model process from exhausting the host.
- Run Alembic as a controlled one-off release step, not concurrently from every API replica.

## Retries and recovery

Pipeline tasks retry transient errors with exponential backoff and jitter. A meeting stays
`transcribing` or `analyzing` while retries are pending and is marked `failed` only when none is left.
A sweeper, scheduled by the `beat` service (run exactly one), queues what was never queued,
restarts stalled processing and ends abandoned captures.

| Setting (`MEETINGMIND_...`) | Default | Meaning |
|---|---|---|
| `TASK_MAX_RETRIES` | 5 | retries before a meeting is marked failed |
| `TASK_RETRY_BACKOFF_SECONDS` | 30 | first backoff step; doubles, capped at 600 |
| `TASK_TIME_LIMIT_SECONDS` | 7200 | hard limit for one task run |
| `TASK_VISIBILITY_TIMEOUT_SECONDS` | 10800 | Redis redelivers an unfinished task after this; kept above the time limit |
| `LIVE_IDLE_TIMEOUT_MINUTES` | 30 | a recording with no new audio this long is ended and processed |
| `SWEEPER_DRY_RUN` | false | the sweeper logs what it would do and changes nothing |

A capture left paused longer than the idle timeout is ended too, because the server is not told
about pauses.

**Upgrading:** start once with `MEETINGMIND_SWEEPER_DRY_RUN=true`. The first sweep picks up meetings
that are already stuck, and finishing one deletes its raw audio unless it is retained. Steps:
[RUNBOOK.md](RUNBOOK.md), which also covers the visibility-timeout tradeoff. Measurements:
[celery-reliability.md](celery-reliability.md).

## Sample data

The seed job can add one sample meeting. `MEETINGMIND_SEED_SAMPLE_MEETING` controls it: unset, it is **on** with the development override (`make up`) and **off** with the base file alone (`make up-prod`, `docker compose -f docker-compose.yml`). A `.env` created before this change sets it to `true` explicitly; remove that line or set `false` before running in production. Turning it off does not delete a sample meeting that already exists: delete it in the console.

## 6. Required Verification Before Calling the Bundle Shippable

Validate a clean-host install, CPU-only mode, GPU mode where supported, bootstrap/invitation flow, WebSocket audio acknowledgements/reconnect, MinIO signed uploads/downloads, AI processing, restart persistence, backup/restore, internal-port isolation, placeholder-secret rejection, and zero meeting-content egress under the default configuration.

## Raw audio retention

A workspace with `raw_audio_retention_days` unset keeps no raw audio: after a meeting is transcribed, the `purge_live_audio` task deletes its raw audio (live parts and assembled WAV, or the imported recording; about two hours of retries). Failed transcriptions and uploads that were never completed keep their files. With a value set, audio is kept; expiring it after that many days is not implemented. Recordings imported before this applied to imports are not purged retroactively.

## Pinned images

Third-party images are pinned so a fresh clone builds the same stack tomorrow as today.

| Service | Image | Pinned on (UTC) |
|---|---|---|
| MinIO server | `cgr.dev/chainguard/minio@sha256:28f164c066f5ed71e8735361910308da83c38782dd239e9a1218f515063a4f9c` (MinIO `RELEASE.2026-12-14T00-10-59Z`) | 2026-12-15 |
| MinIO client (bucket init) | `cgr.dev/chainguard/minio-client@sha256:22eb4134f7aeea47620be87eb369e39734a19aa4bd7914d58391e70c7b483dd0` | 2026-12-15 |

Both are set through `MINIO_IMAGE` / `MINIO_CLIENT_IMAGE` (see `.env.example`), so swapping the S3 backend needs no compose edit.

**Why Chainguard:** the upstream `minio/minio` community project stopped publishing images and its GitHub repository is archived (last release `RELEASE.2025-10-15T17-29-55Z`); the previously pinned `minio/minio:RELEASE.2024-12-18T13-15-44Z` is no longer pullable. Chainguard keeps rebuilding the image.

**Updating a pin:** `docker pull cgr.dev/chainguard/minio:latest`, read the new digest from `docker image inspect --format '{{index .RepoDigests 0}}'`, then change the default in `docker-compose.yml`/`.env.example` and the date above in one commit.

**Follow-up (Phase 4):** evaluate RustFS and Garage as maintained MinIO replacements using a backend-agnostic S3 compatibility test (put/get, multipart, presigned URLs, healthcheck). The app also still uses MinIO root credentials; a least-privilege service account is planned.

Other pins: `pgvector/pgvector:pg16`, `redis:7-alpine`, `nginx:1.27-alpine`, `ollama/ollama:0.5.4` (tag-pinned, not digest-pinned yet).

## AI providers

Speech-to-text, LLM and embeddings are configured separately (`MEETINGMIND_STT_*`, `MEETINGMIND_LLM_*`,
`MEETINGMIND_EMBEDDING_*`: `PROVIDER`, `MODEL`, `BASE_URL`, `API_KEY`). Everything is local by default.

| Role | `PROVIDER` values | Local default |
|---|---|---|
| STT | `local`, `openai` | faster-whisper (`MEETINGMIND_STT_MODEL_SIZE`; `STT_MODEL` applies to `openai` only) |
| LLM | `ollama`, `openai` | `llama3.2:1b` |
| Embeddings | `ollama`, `openai` | `nomic-embed-text` (must be 768 dimensions) |

`openai` means any OpenAI-compatible API and has **no default URL**: without a `BASE_URL` the services
refuse to start, so meeting content goes to a hosted provider only when an operator names it. Example
values for Groq are in `.env.example`.

Hosted speech-to-text converts audio to 16 kHz mono WAV and sends it in 10 minute pieces (about 19 MB;
Groq's free tier accepts 25 MB) with a 5 second overlap. A 429 or 5xx is retried with the task backoff,
never sooner than the provider's `retry-after`; a short rate limit is waited out inside the call. Other
4xx answers (bad key, unknown model) fail the meeting at once.

A transcript longer than `MEETINGMIND_LLM_MAX_INPUT_CHARS` (default 8000 for Ollama, 16000 for `openai`)
is processed in parts: action items and decisions are collected from every part, and the parts'
summaries are summarised again.

`MEETINGMIND_LLM_CHAT_MODEL` (`openai` provider only) answers Ask AI questions with another model. On Groq
each model has its own rate limit, so questions stop using up the summaries' budget.

`MEETINGMIND_DEMO_DAILY_QUESTION_LIMIT` (default 0, off) caps Ask AI questions per UTC day in the same way,
counted in Redis (if Redis is unreachable the question is answered and the failure is logged).

`MEETINGMIND_DEMO_DAILY_MEETING_LIMIT` (default 0, off) refuses new meetings past that many per UTC
day, across all workspaces, with HTTP 429 and a readable message. Deleting a meeting does not free a
slot. It caps meetings only: Ask AI questions also spend a hosted provider's quota. Two requests
arriving together can exceed it by one.

**Changed:** embeddings no longer use `MEETINGMIND_LLM_BASE_URL` or `MEETINGMIND_LLM_API_KEY`. If you
pointed Ollama somewhere else, set `MEETINGMIND_EMBEDDING_BASE_URL` too. An `openai` provider that
relied on the built-in api.openai.com address must now set its `BASE_URL`.

## Demo images

`docker-compose.demo.yml` on top of the base file runs the opt-in demo: the slim backend image, speech-to-text
and LLM on Groq, embeddings local, diarization off, at most 20 meetings and 60 Ask AI questions a day, and
Ask AI on `openai/gpt-oss-120b`. It needs `MEETINGMIND_STT_API_KEY` and `MEETINGMIND_LLM_API_KEY`; provider
settings in `.env` are ignored.

```bash
docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d --build --wait
```

The slim image (`--build-arg LOCAL_AI=false`) has no local speech-to-text and refuses to start with
`MEETINGMIND_STT_PROVIDER=local`. The demo frontend is built with an empty API address, so one image works
behind any hostname.

`.github/workflows/demo-images.yml` builds both demo images on native amd64 and arm64 runners for every pull
request that touches the apps, and on `main` publishes `ghcr.io/<owner>/meetingmind-demo-api:<commit SHA>`
and `...-demo-web:<commit SHA>`. To run published images, set `MEETINGMIND_DEMO_API_IMAGE` and
`MEETINGMIND_DEMO_WEB_IMAGE` and use `up -d --no-build`. Sizes and memory: [IMPROVEMENTS.md](IMPROVEMENTS.md).

## Model downloads

`ollama-init` runs `scripts/ollama-init.sh`, which pulls only the models that `ollama list` does not show,
and only for providers set to `ollama`. With the models cached, the stack starts without internet access.
A cached model is never refreshed; to update one: `docker compose exec ollama ollama pull <model>`.

## Healthchecks worth knowing

- The MinIO image has no curl/wget, so its check speaks HTTP through bash `/dev/tcp` and must send a `Host` header (otherwise MinIO answers 400).
- Inside the frontend/nginx containers use `127.0.0.1`, not `localhost`: busybox `wget` resolves `localhost` to `::1`, where the server does not listen.
- `minio-client` has no shell, so bucket creation is a single `mc mb --ignore-existing` one-shot container.
