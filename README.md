# MeetingMind

A self-hosted AI meeting assistant. A Chrome extension records a Google Meet call, and your own server turns
it into a transcript, a summary, decisions and action items, and answers questions about past meetings with
citations back to the transcript.

Speech-to-text and the language model run locally by default, so meeting content stays on your machine.
Hosted providers are an explicit opt-in.

## What it does

- Captures a Meet tab and your microphone from a Chrome extension; recordings can also be uploaded.
- Writes the transcript, an executive summary, decisions and action items.
- Searches across meetings and answers questions with cited sources ("Ask AI").
- Separates speakers when diarization is turned on (needs a Hugging Face token; off by default).

## How it works

```mermaid
flowchart LR
    ext[Chrome extension] -- audio over WebSocket --> nginx
    browser[Web console] --> nginx
    nginx --> web[Next.js]
    nginx --> api[FastAPI]
    nginx -- recordings --> minio[(MinIO)]
    api --> pg[(PostgreSQL + pgvector)]
    api -- jobs --> redis[(Redis)]
    redis --> worker[Celery worker]
    worker --> minio
    worker --> pg
    worker --> stt["Speech-to-text<br/>faster-whisper"]
    worker --> llm["LLM and embeddings<br/>Ollama"]
    api --> llm
```

In demo mode, speech-to-text and the LLM go to Groq instead, embeddings stay on Ollama, and a Cloudflare
Tunnel provides the public HTTPS address.

## Run it

You need Docker with Compose v2, `make` and Python 3.

```bash
make up
```

This creates `.env` with generated secrets (and prints the owner password once), builds the images, downloads
the local models and waits until every service is healthy. Then open <http://localhost>. The first run takes
a while. `make down` stops it and keeps your data; `make help` lists the other commands.

Then [install the Chrome extension](apps/extension/README.md).

## Public demo on a laptop

```bash
make demo-up      # needs a Groq API key; prints a temporary HTTPS link and a read-only login
make demo-seed    # two real meetings from public-domain audio
make demo-down
```

See [DEPLOYMENT.md](DEPLOYMENT.md) for what is sent where, the limits and the safeguards.

## Known limits

- Deleting a meeting hides it; its transcript and recording stay in storage, and nothing expires recordings.
- The extension is not in the Chrome Web Store; load it unpacked.
- Only Google Meet is supported for live capture.
- Names and project terms are often misheard ([#52](https://github.com/rudrabhavsar7/MeetingMind/issues/52)).

## Team and contributions

| Member | Role | Contributions |
|---|---|---|
| Ambaliya Prashant Vrajlal (Prashant) | Frontend development | UI and application screens, frontend components and interactions, connecting the frontend to backend APIs, user experience |
| Rudra Bhavsar | Backend & database development | Backend API, database architecture and integration, meeting data management, backend business logic |
| Jenil Captain | AI/ML development | AI/ML pipeline, machine learning and NLP functionality, meeting analysis, AI-powered processing and integration |
| Arnish Mistry (Arnish19) | DevOps / CI/CD & deployment | Docker and Docker Compose infrastructure, GitHub Actions and backend CI, PostgreSQL/pgvector infrastructure, Redis-backed Celery workers (MM-401), health checks and reliability safeguards |

### Post-semester enhancement round

Arnish Mistry: end-to-end fixes, live capture and Celery reliability, slim demo images and demo deployment.
Measurements are in [05-devops/IMPROVEMENTS.md](05-devops/IMPROVEMENTS.md); the changes are in the
[merged pull requests](https://github.com/rudrabhavsar7/MeetingMind/pulls?q=is%3Apr+is%3Amerged+author%3AArnish19).

## Code and documentation

| Path | Contents |
|---|---|
| `apps/backend` | FastAPI API and Celery worker |
| `apps/frontend` | Next.js web console |
| `apps/extension` | Chrome (Manifest V3) capture extension |
| `nginx`, `docker-compose*.yml` | Reverse proxy and deployment |

- [Documentation map](DOCUMENTATION.md)
- [Product requirements](01-product/prd.md)
- [API specification](04-backend/api-specification.md) and [data dictionary](04-backend/data-dictionary.md)
- [Live capture protocol](04-backend/realtime-protocol.md)

AI assistants working in this repository start with [AGENTS.md](AGENTS.md).
