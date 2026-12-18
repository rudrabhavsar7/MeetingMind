---
Title: MeetingMind — DevOps Improvements Log (measured)
Status: Living document
Owner: Arnish Mistry (DevOps / backend infrastructure)
---

# Improvements log

Every number here was measured on a real run; the command is next to it. Nothing is estimated.
Single runs, not averages: network-bound timings (image builds) vary run to run, so treat time
deltas as indicative and size deltas as exact.

Measurement machine: Linux 7.3 x86-64 laptop, Docker 29.10 (classic builder, no BuildKit cache),
residential network. Date: 2026-12-15/16.

## 1. CI works at all

| | Before | After |
|---|---|---|
| Result of CI on `main` | **Invalid workflow — 0 jobs ran** (GitHub: "workflow file issue", 0 s). Run `39014285951`, 2026-10-17. Cause: `sleep: 10` is not a valid step key. | **Green**, first run on `enhance/v1`: run `49595602500` |
| Backend job | did not run | 2 m 43 s (16:55:32 → 16:58:15 UTC) |
| Frontend job | did not run | 1 m 44 s (16:55:32 → 16:57:16 UTC) |
| Extension job | never existed | still not in CI (planned, Phase 4 item 5) |
| Wall time, whole workflow | n/a | ≈ 2 m 44 s (e2e job gated off) |

For context only: the last green run of the **older** workflow (`33926158372`, 2026-09-04) took
61 s wall clock (backend 57 s, frontend 57 s, extension 26 s). It is not comparable: it ran before
the lockfile drifted and had an extension job; the new run installs a much larger locked
dependency set (torch etc.) and has no extension job yet.

Fixes: valid YAML (verified with `actionlint`), Poetry installed before `setup-python`'s Poetry
cache, cache keyed on `poetry.lock`, Node 22.

```bash
gh run list --branch enhance/v1                       # run ids
gh run view 49595602500 --json jobs --jq '.jobs[]|"\(.name) \(.startedAt) \(.completedAt)"'
docker run --rm -v "$PWD":/repo -w /repo rhysd/actionlint:latest   # workflow lint
```

## 2. Docker images build

| Image | Before (committed state) | After |
|---|---|---|
| Backend | **Build fails** in 42 s: `pyproject.toml changed significantly since poetry.lock was last generated` | builds |
| Frontend | **Build fails** in 3.2 s: `npm ci` rejects the npm-11 lockfile under `node:20` (npm 10) | builds |

```bash
time docker build -t mm-audit-backend apps/backend      # before: exit 1, 42.0 s
docker build -t mm-audit-frontend apps/frontend         # before: exit 1, 3.2 s
```

## 3. CPU-only backend image (PyTorch CPU wheels, CUDA as a build arg)

"Before" is not the committed repo (which cannot build); it is the committed Dockerfile with only
the lockfile regenerated (`poetry lock`) so that it builds — Python 3.11, torch **2.15.0+cu132**
from PyPI with its `nvidia-*` wheels. "After" is the same app on Python 3.12 with torch
**2.8.0+cpu** from `download.pytorch.org/whl/cpu`. The torch version also changed (2.15 → 2.8,
needed for pyannote, see below), so the delta is the CPU wheel switch plus that pin; the 6.76 GB
venv layer in the baseline is dominated by CUDA libraries.

Both are **cold** builds (`--no-cache`), one run each, built one after the other.

| | Before | After | Change |
|---|---|---|---|
| Image size | 11,005,582,058 B (**11.0 GB**) | 3,327,728,650 B (**3.33 GB**) | **−69.8 %** |
| Cold build time | 1783 s (29 m 43 s) | 1308 s (21 m 48 s) | −475 s (−26.6 %); network-dependent |
| `torch.cuda.is_available()` | n/a (needs GPU) | `False` (CPU wheel) | |
| `import pyannote.audio` | **fails** (`torchaudio` has no `AudioMetaData`) | works | bug fix, see below |

```bash
# before (scratch copy of the original Dockerfile + regenerated lock)
time docker build --no-cache -t baseline apps/backend; docker image inspect baseline --format '{{.Size}}'
# after
time docker build --no-cache -t mm-backend-cpu apps/backend; docker image inspect mm-backend-cpu --format '{{.Size}}'
# GPU hosts
docker build --build-arg TORCH_VARIANT=cu126 -t mm-backend-gpu apps/backend
# or via compose:  TORCH_VARIANT=cu126 docker compose build api worker
```

Bug found while measuring: `pyannote-audio 3.4` imports `torchaudio.AudioMetaData`, which
torchaudio ≥ 2.9 removed. The stale lock had hidden this; the fresh resolve picked torchaudio 2.11,
so diarization could never load. Fixed by pinning `torch`/`torchaudio` `<2.9`.

Diarization can be switched off for CPU laptops with `MEETINGMIND_DIARIZATION_ENABLED=false`
(no pyannote load, no Hugging Face token needed). Whisper model size is `MEETINGMIND_STT_MODEL_SIZE`
(default `base`; `tiny` is faster on CPU).

## 4. Frontend image

| | Before | After |
|---|---|---|
| Build | fails at `npm ci` (3.2 s) | builds, cold `--no-cache`: **234 s** |
| Size | n/a | 320,496,854 B (**320 MB**) |

```bash
time docker build --no-cache -t mm-frontend-after apps/frontend
docker image inspect mm-frontend-after --format '{{.Size}}'
```

## 5. Other measured facts

| Item | Before | After | Command |
|---|---|---|---|
| Celery tasks registered by the worker | **0** | 4 (`ping`, `process_audio`, `generate_summary`, `build_embeddings`) | `celery_app.loader.import_default_modules(); list(celery_app.tasks)` |
| `alembic check` | drift: `transcript_segments.deleted_at` | `No new upgrade operations detected` | `alembic check` against pgvector/pg16 |
| Alembic `upgrade head → downgrade base → upgrade head` | clean | clean (3 migrations) | `alembic upgrade head && alembic downgrade base && alembic upgrade head` |
| Backend tests | 107 passed | 118 passed | `poetry run pytest -q` |

## `make up` reliability (2026-12-16)

Measured on Docker Compose 5.8.1 in a scratch stack (`COMPOSE_PROJECT_NAME=mmfix`) while a second
MeetingMind stack held the default ports.

| Check | Command | Before | After |
|---|---|---|---|
| Fresh start on free ports | `make up; echo $?` | exit 2, `container mmfix-seed-1 exited (0)` | exit 0, and exit 0 again on rerun |
| Seed failure still fails | `MEETINGMIND_SEED_ADMIN_PASSWORD=short ./scripts/compose-up.sh` | not measured | exit 1 |
| 7 busy ports | `make up` | names only port 9000, stack left half started | lists all 7 before creating anything |
| Dev nginx bind | `docker compose ps nginx` | `0.0.0.0:18080`, `[::]:18080` | `127.0.0.1:18080` |
| `api` recreated with a new address | `curl -w '%{http_code}' http://localhost:18080/api/v1/health/ready` | 502 until nginx restarts | 200 |

The base `docker-compose.yml` alone still publishes nginx on all interfaces.

## Log of what is still unmeasured

Reliability (task failure rate, retry behaviour), p95 latency, search latency/recall, backup/restore
times and load-test throughput are **not measured yet**; they will be added as Phase 4 items land.

## CI: second green run on `enhance/v1`

GitHub Actions run `49617733111`: Backend 2m17s, Frontend 55s (warm npm/poetry caches), e2e job skipped (gated by `vars.ENABLE_E2E`).
Command: `gh run view 49617733111 --json jobs --jq '.jobs[] | [.name, .startedAt, .completedAt] | @tsv'`.

## CPU transcription speed (faster-whisper, 1-minute clip)

Real measurement, no estimates. Clip: first 60.0 s of the public-domain LibriVox "Gettysburg Address" recording
(`archive.org/download/gettysburg_address_librivox/gettysburg_address_lincoln.mp3`), converted with
`ffmpeg -t 60 -ar 16000 -ac 1 -c:a pcm_s16le`. Run inside the production backend image (`worker` container,
Python 3.12, torch 2.8.0+cpu, faster-whisper `compute_type="int8"`, `device="cpu"`, `beam_size=5`, `language="en"`)
on the dev machine (16 logical cores, 15 GB RAM, other containers running at the same time):

```
docker exec mmfresh-worker-1 python /tmp/bench.py <size>   # times WhisperModel(...) load and transcribe() separately
```

| Model | First load (incl. download) | Transcribe 60 s audio | Real-time factor | Words |
|---|---|---|---|---|
| tiny | 18.7 s | 1.3 s | 0.02 | 109 |
| base (default) | 28.0 s | 2.2 s | 0.04 | 109 |
| small | 89.8 s | 6.1 s | 0.10 | 109 |

One run per model (not averaged). Spoken text was identical in length; `tiny`/`base` misspelled "LibriVox"
(`Librevox`, `Libravox`) while `small` got it right. Weights are cached in the `modelcache` volume, so the load cost
is paid once. A 16-core desktop is faster than a typical laptop: treat these as an upper bound on speed, not a promise.
`base` stays the default (smallest download, still far faster than real time); set `MEETINGMIND_STT_MODEL_SIZE=small` for accuracy.

## Compose: fresh-clone start-up

Clean copy of the working tree (`git ls-files -co --exclude-standard`), `.env` generated by `scripts/init-env.sh`, then
`docker compose up -d --build --wait` with an isolated project name and alternate ports:

- First attempt: failed on the frontend healthcheck (busybox `wget` resolved `localhost` to `::1`) after 17 min 26 s (cold image builds + pulls).
- Second attempt: failed on the MinIO healthcheck (HTTP 400 without a `Host` header) after 10.9 s.
- Third attempt: all services healthy or exited 0 in 2 min 40 s (images already built; model weights for Ollama pulled during this run).

Final state (`docker compose ps -a`): api, frontend, minio, nginx, ollama, postgres, redis, worker healthy;
migrate, minio-init, ollama-init, seed exited 0. `GET /api/v1/health/ready` → database/redis/storage `ok`;
login with the seeded owner → HTTP 200; seeded chunks: 3 rows, 768 dimensions (real `nomic-embed-text` embeddings).

## Live capture end to end (2026-12-16)

Measured on a local merge of `enhance/v1`, `feature/live-audio-handoff` (PR #24) and `fix/e2e-blockers`.
Clip: first 60 s of the LibriVox "Gettysburg Address" (URL above). CPU only, `base` Whisper,
`llama3.2:1b`, `nomic-embed-text`, diarization off. Client: `apps/backend/scripts/e2e_live_capture.py`.

Before (merge of the two branches, no fixes), found by running the flow:

| Step | Result |
|---|---|
| `POST /extension/connect` | 500 (membership looked up by a non-existent composite key) |
| `POST /meetings/live` | 500 (`created_by_user_id` not set) |
| pipeline-events through Nginx | 404 (no upgrade headers) |
| Transcription | crashed (storage download, then no event loop after assembly) |
| Task statuses | not in the Postgres enums, so runs and their failure handler both failed |
| `GET /summaries` | 500 (lazy load) |
| Summary | "Summary generation failed." with status `completed` (output not JSON) |
| Lost audio / reconnect | acknowledgements froze (ack 9 and 8 of 29) |

After, one run each:

| Scenario | Command suffix | Last ack / last frame | `/end` to `meeting_completed` |
|---|---|---|---|
| Real-time stream | (none) | 119 / 119 | 26.1 s |
| Socket dropped at 20 s | `--drop-after 20 --speed 4` | 119 / 119 | 42.2 s |
| 8 frames lost | `--gap 40:47 --speed 4` | 119 / 119 | 24.8 s |

The first pipeline run on an empty model cache took longer (59.8 s, Whisper download included).
Backend tests: 178 passed on the plain merge, 199 after the fixes (`pytest -q`); extension 28 (`npm test`).

## Celery reliability (2026-12-16)

One run each on a CPU-only Docker Compose stack. Setup and reproduction commands:
[celery-reliability.md](celery-reliability.md). Operating notes: [RUNBOOK.md](RUNBOOK.md).

| Failure | Before | After |
|---|---|---|
| Task delivered twice | transcript doubled, meeting stuck | rows replaced or task skipped |
| Summary regenerated | second summary added, meeting `failed` in between | new current version; earlier ones and user edits kept |
| Permanent failure reaches clients | 182 s | immediately |
| Ollama down during embeddings | `completed` but unsearchable | retried; `completed` once searchable |
| Worker process killed | task lost | redelivered within 1 s |
| Worker container killed | stuck | redelivered after the visibility timeout (415 s measured at 360 s) |
| Redis down at `/end` | stuck for good | queued by the sweeper (166 s after Redis returned) |
| Capture abandoned | `recording` for good | ended after the idle timeout (188 s measured at 120 s) |
| Silent recording | not measured | `failed`, `EMPTY_TRANSCRIPT`, 2 s after `/end`; no invented summary |

## Slim demo image and stack memory (2026-12-18)

The demo uses hosted speech-to-text and LLM, so its backend image leaves out PyTorch, faster-whisper and
pyannote (`--build-arg LOCAL_AI=false`). amd64, classic builder, `docker image inspect --format '{{.Size}}'`.

| Backend image | Full (`LOCAL_AI=true`) | Slim |
|---|---|---|
| Size | 3,328,256,540 B (**3.33 GB**) | 1,143,999,304 B (**1.14 GB**), −65.6 % |

In the slim image, `ffmpeg` and `curl` with their libraries are one 461 MB layer and the Python environment
is 250 MB (`docker history`).

**Memory of the whole stack.** Sum over all containers of cgroup `memory.current` minus `inactive_file` (what
`docker stats` shows), sampled 5 times a second. Fresh stack, 120 s to settle, 60 s idle, then the 208 s
scripted meeting streamed in real time through `e2e_live_capture.py` (which also asks one question). One run
each, x86-64; arm64 memory is not measured. The operating system and Docker daemon are not included.

| | Demo (slim, Groq) | Local AI (full image, Whisper + `llama3.2:1b`) |
|---|---|---|
| Idle, mean / peak | 736 / 773 MiB | 864 / 906 MiB |
| Processing, peak | **1575 MiB** | 4464 MiB |
| `ollama` at the peak | 605 MiB (embeddings) | 3113 MiB |
| `worker`, own peak | 264 MiB | 932 MiB |
| `api`, own peak | 334 MiB | 428 MiB |
| `/end` to completed | 8.8 s | 121.8 s (includes the Whisper download) |

The demo stack is under the 4 GB target with room to spare; the local-AI stack is not. No container
restarted or was OOM killed.

**Disk.** `ollama/ollama:0.5.4` is 4,915,688,464 B (4.92 GB), more than all the other demo images together,
and the demo uses it only for embeddings.

## Public demo through a Cloudflare quick tunnel (2026-12-18)

`make demo-up` on the laptop, then every request below sent to the public `trycloudflare.com` address. One run
each, with the 208 s scripted meeting.

| Step | Command or action | Result |
|---|---|---|
| Live capture as admin | `e2e_live_capture.py --base <public URL>` (real-time stream over `wss`) | `/end` to completed 14.4 s, 4 decisions, 4 action items |
| MP3 import as admin | upload of 2,502,784 B through the presigned URL | completed 19 s after `import-complete`, 4 decisions, 4 action items |
| Playback as viewer | `Range: bytes=0-4095` on each `media-url` | 206 for the captured and the imported recording |

Memory with the tunnel, one `docker stats --no-stream` after those runs: all containers together about
1.54 GiB, of which `cloudflared` 32 MiB. Its image is 99,350,703 B.

Found on the way: an imported recording never had playback (`media-url` only looked for live audio). Fixed.


## Local AI baseline on a scripted meeting (2026-12-17)

The reference for comparing hosted providers. Audio: [meeting-script.md](../06-testing/meeting-script.md),
spoken by Piper (208 s, one synthetic voice: cleaner than a real meeting, so speech-to-text figures are
optimistic). CPU only, `base` Whisper, `llama3.2:1b`, `nomic-embed-text`, diarization off, fresh Compose
project, one measured run each after a warm-up, client `apps/backend/scripts/e2e_live_capture.py`
(`--seconds 60` / `230`, real time).

| | 60 s clip | 208 s clip |
|---|---|---|
| `/end` to `meeting_completed` | 43.9 s | 88.0 s |
| Transcription task | 5.0 s | 10.8 s |
| Summary, action items, decisions task | 36.4 s | 72.1 s |
| Embedding task | 1.4 s | 2.6 s |

Quality on the 208 s clip, judged by hand against the script's answer key:

| Measure | Result |
|---|---|
| Word error rate (case, punctuation, date spelling ignored) | 7 of 515 words, 1.4 % (`Elena` heard as `Alina`) |
| Decisions | 2 of 4 found (launch date, database), plus 1 item that is not a decision |
| Action items | 2 of 4 found (reminder bug, backups), plus 3 extra: a decision, a sub-step, a restore test credited to the wrong person |
| Summary | launch date right; says the backups are for the hosted service, which the meeting rejected |

The word error rate command: `python3 wer.py script.txt < transcript.txt` (word-level edit distance).

## Small local model returned the wrong JSON shape (2026-12-17)

Once summary errors reached the task (issue #29), `llama3.2:1b` in Ollama's `format: "json"` mode failed
often enough that a meeting could not finish; before that change the same replies were stored as empty
lists. Passing a JSON schema as `format` constrains the output.

| 10 calls each, on the 208 s script | `format: "json"` | JSON schema |
|---|---|---|
| Unusable summaries | 1 | 0 |
| Unusable action item replies | 2 | 0 |
| Unusable decision replies | 6 | 0 |
| 60 s clip, `/end` to completed | 95.2 s (2 retries), 1 run | 43.9 s (no retry), 1 run |
| 208 s clip | not completed after about 10 minutes, 4 attempts | 88.0 s (first attempt) |

The call counts come from a probe that runs the three `LLMService` methods inside the worker container; the
`format: "json"` column patches the request body back to the old value.

## Local LLM vs Groq LLM (2026-12-18)

Speech-to-text was **local `base` Whisper in both columns** (all providers: next section). Local
is `llama3.2:1b` (8192 token context); Groq is `openai/gpt-oss-20b`, reasoning effort `low`, free tier.
Embeddings local. One run each, CPU laptop. Stream speed: real time for the scripted clips, 4x for the
recording. The recording is the first 900 s of the LibriVox reading of *A Scandal in Bohemia*
(`adventures_sherlockholmes_1007_librivox`), a 12,032 character transcript: processed in parts locally
(over 8000), in one request on Groq (under 16000).

| | Local | Groq LLM |
|---|---|---|
| Summary, actions, decisions task: 60 s | 33.8 s | 5.9 s |
| Summary, actions, decisions task: 208 s | 64.6 s | 2.1 s |
| Summary, actions, decisions task: 900 s | 282.8 s | 28.6 s (includes rate limit waits) |
| `/end` to completed: 208 s | 79.4 s | 15.7 s |
| `/end` to completed: 900 s | 343.6 s | 87.6 s |
| 60 s: decisions (key: 1) | the 1, plus 1 wrong | the 1, plus 1 wrong |
| 60 s: action items (key: 1) | the 1, plus 5 wrong | the 1 |
| 208 s: decisions (key: 4) | 2, plus 1 wrong | 3 |
| 208 s: action items (key: 4) | 3 | 3 |
| 900 s: action items and decisions (a story: none) | 7 and 10 invented | 0 and 0 |
| 900 s: summary | invents a murder | describes the story |

Items were judged by hand. The local model varies between runs: the earlier baseline found 2 of 4 action
items with 3 extra on the same 208 s clip. On the 60 s clip Groq added a year the audio never says.

**Speech-to-text, local `base` Whisper, real recording:** 73 errors in 2187 words, **3.3 %** word error
rate, against the Project Gutenberg text (eBook 1661). The spoken LibriVox introduction is excluded; case
and punctuation are ignored. A clear single narrator and a well known text, so meetings will do worse.

**Free tier limits seen on the account** (`x-ratelimit-*` response headers, `gpt-oss-20b`): 100 requests per
day, replenished one every 14 min 24 s, and 8000 tokens per minute. A meeting under 16,000 characters is 3
requests. Ask AI got HTTP 429 right after the 900 s clip was summarised (issue #43).

## Local vs Groq, speech-to-text and LLM (2026-12-18)

**All figures are single runs on one laptop and one free Groq account. Do not read small differences as
real: the local model's output changed between two runs of the same clip, and network time varies.**

Local = `base` Whisper + `llama3.2:1b`. Groq = `whisper-large-v3-turbo` + `openai/gpt-oss-20b` (reasoning
effort `low`). Embeddings local in both. Clips as in the sections above (60 s and 208 s of the scripted
meeting, 900 s of the LibriVox recording). Per-run output: `/end` to `meeting_completed` from
`apps/backend/scripts/e2e_live_capture.py`, stage times from the worker log.

| | Local | Groq |
|---|---|---|
| Transcription task: 60 s / 208 s / 900 s | 5.0 / 10.5 / 49.6 s | 0.9 / 1.7 / 6.3 s |
| Summary, actions, decisions task: 60 s / 208 s / 900 s | 33.8 / 64.6 / 282.8 s | 2.6 / 1.9 / 22.1 s |
| `/end` to completed: 208 s / 900 s | 79.4 / 343.6 s | 7.3 / 36.7 s |
| `/end` to completed: 60 s | not comparable (the local run downloaded Whisper) | 13.0 s (one connection error, retried after 3 s) |
| Word error rate, scripted 208 s | 1.4 % (7 of 515) | 1.4 % (7 of 515) |
| Word error rate, LibriVox 900 s | 3.3 % (73 of 2187) | 3.6 % (79 of 2187) |
| 208 s: decisions found (key: 4) | 2, plus 1 wrong | 4 |
| 208 s: action items found (key: 4) | 3 | 4 |
| 60 s: decisions / actions (key: 1 / 1) | 1 + 1 wrong / 1 + 5 wrong | 1 / 1 |
| 900 s, a story: decisions / actions | 10 / 7 invented | 0 / 1 |
| 900 s: summary | invents a murder | describes the story |

Groq's speech-to-text did not beat local `base` Whisper on the real recording (3.6 % against 3.3 %, one run
each), so the hosted benefit is speed, not accuracy; both misheard the scripted `Elena` as `Alina`. Both
word error rates exclude the spoken LibriVox introduction and ignore case and punctuation. The one action
item on the story is the narrator reading out the visitor's note (be in your chamber at eight).

### Limits read from the account's response headers

| Model | Requests | Tokens | Audio |
|---|---|---|---|
| `openai/gpt-oss-20b` | 100 per day, replenished one per 14 min 24 s | 8000 per minute | |
| `openai/gpt-oss-120b` | 100 per day, replenished one per 14 min 24 s | 8000 per minute | |
| `whisper-large-v3-turbo` | 100 per day, replenished one per 14 min 24 s | | no header; Groq's rate limit page lists 1800 s per hour and 7200 s per day |

Each model has its own budget: in one session `gpt-oss-20b` showed 86 requests left while
`gpt-oss-120b` showed 99. Hosted speech-to-text costs one request per 10 minutes of audio.

### Ask AI on its own model

Questions share a model's budget with the summaries: right after a 900 s meeting was summarised, two
Ask AI questions got HTTP 429 on `gpt-oss-20b` and fell back to transcript excerpts (issue #43).
`MEETINGMIND_LLM_CHAT_MODEL=openai/gpt-oss-120b` moves them to the other budget. "What did the team decide
about the database, and why?" on the 208 s meeting, 3 questions each: both models answered all 3 correctly
(own Postgres server; the hosted service is over budget after year one; member data stays in the library
network). `120b` cited its sources more precisely; `20b` twice worded the reason loosely. The questions
took 0.6 to 1.2 s. The question cap and meeting cap were checked live: the second question and a new
meeting were refused with HTTP 429 and `Demo limit reached: ...`.

## Joining hosted speech-to-text pieces (2026-12-18)

Recordings over 10 minutes are sent in overlapping pieces. Keeping whole segments by their midpoint repeated
words at both cuts of a 1300 s test clip, so the pieces are now joined word by word
(`app/services/transcript_merge.py`).

Clip: 1300 s of the LibriVox reading above from 33.8 s (`ffmpeg -ss 33.8 -t 1300`), an offset chosen so that
both cuts (10:00 and 20:00) fall inside speech. One Groq `whisper-large-v3-turbo` transcription (3 requests);
both merges ran on those saved responses, so only the merge differs.

| | Segment midpoint | Word-level join |
|---|---|---|
| Word errors against the book text | 98 of 3096 (3.2 %) | 82 of 3096 (2.6 %) |
| Repeated at 10:00 | "not at all" | none |
| Repeated at 20:00 | "my own seal imitated my photograph bought we were both in the photograph" | none |
| Neighbouring segments overlapping in time | 2 | 0 |
| Segments out of start-time order | 0 | 0 |

The API times segments, not words, so the times of a segment split at a cut are estimated from word lengths.

## Public demo address: printed before it worked

2026-12-18, one laptop on a home network, Cloudflare quick tunnels.

Before: `make demo-up` printed the address as soon as cloudflared logged it, about 0.8 s before the tunnel
registered, with no further check. For one such address,
`curl -s -H 'accept: application/dns-json' 'https://1.1.1.1/dns-query?name=<name>&type=A'` still answered
`"Status":3` (no such name) 3 min 13 s after registration and `"Status":0` at 4 min 18 s. For another,
six such queries 5 s apart alternated between 3 and 0.

After: the address is printed only when it has kept working for 60 s. Two `make demo-down && make demo-up`
runs on the final code took 668 s and 403 s (bash `$SECONDS` around `make demo-up`, images cached), mostly
waiting for names to be published; the first replaced one tunnel. After each, six queries 3 s apart all
answered `"Status":0`, and `/nginx-health`, `/login` and `/api/v1/health` returned 200 through the tunnel.
Two earlier runs on the first version of the fix took 594 s and 496 s.
