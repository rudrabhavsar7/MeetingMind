---
Title: MeetingMind — Backend: API Specification
Version: 1.1.0
Status: Approved
Owner: Lead Backend Engineer
Last Updated: 2026-07-10
Dependencies: 04-backend/database-schema.md
Related Documents:
  - 01-product/api-requirements.md
  - 02-engineering/api-design.md
  - 02-engineering/jira-api-contracts.md
---

# MeetingMind Backend: API Specification

## 1. Overview
MeetingMind utilizes a RESTful API built with FastAPI (Python). FastAPI provides automatic OpenAPI (Swagger) documentation. This document outlines the core domain routes and design patterns.

## 2. API Design Principles
* **Base URL:** `/api/v1`
* **Content Type:** `application/json` for REST requests, binary or base64 audio chunks for extension live WebSocket streams, and presigned object-storage uploads only for recording imports.
* **Authentication:** Bearer token (JWT) in the `Authorization` header.
* **Pagination:** Cursor-based pagination for large collections (e.g., `?cursor=abc123&limit=50`).
* **Error Handling:** Standardized JSON error responses following RFC 7807 (Problem Details).

## 3. Standard Response Formats

Endpoint-level request and response contracts live in `02-engineering/jira-api-contracts.md`. This API specification defines architecture-level conventions; the Jira API contract document defines implementation-ready payloads, auth rules, error cases, status codes, stream events, and required tests.

### Success
```json
{
  "data": { ... },
  "meta": { "next_cursor": "def456", "has_more": true, "limit": 50 } // Optional, for lists
}
```

### Error
```json
{
  "type": "https://api.meetingmind.io/errors/not-found",
  "title": "Resource Not Found",
  "status": 404,
  "detail": "The requested meeting does not exist in this workspace.",
  "instance": "/api/v1/workspaces/{workspace_id}/meetings/{meeting_id}"
}
```

Errors must follow RFC 7807 Problem Details directly at the response top level. Do not return a separate `{ "error": ... }` envelope for HTTP API errors. Validation errors may add an `errors` array with field-level details.

## 4. Core Endpoints

The list below is an architectural inventory. Implementers must use `02-engineering/jira-api-contracts.md` for exact payloads and test cases.

### 4.1 Authentication (`/auth`)
Handled through email/password for v1. A fresh deployment bootstraps its first Owner and default workspace; registration becomes invitation-only afterward. OAuth providers may be added later as explicit product work. Authentication issues short-lived bearer access tokens and rotating refresh tokens stored as HttpOnly cookies.
* `GET /auth/bootstrap-status`
* `POST /auth/register` -> Bootstrap the first Owner/workspace or accept a valid invitation.
* `GET /auth/invitations/{token}`
* `POST /auth/password/forgot`
* `POST /auth/password/reset`
* `POST /auth/login`
* `POST /auth/refresh`
* `POST /auth/logout`
* `GET /auth/me` -> Returns current user and their accessible workspaces.
* `POST /auth/change-password` -> Verify current password, update it, and revoke other sessions.
* `PATCH /users/me` -> Update the current user's display name.

### 4.2 Workspaces (`/workspaces`)
v1 exposes one default workspace per deployment while retaining workspace-scoped paths and membership checks. Additional workspace creation and switching are v1.2 capabilities.
* `GET /workspaces` -> Return the user's active workspace; at most one item in v1.
* `GET /workspaces/{id}`
* `PATCH /workspaces/{id}`
  * **Experimental, off by default:** `settings.stt_glossary`, a list of up to 30 names or terms given to
    speech-to-text as a prompt for new recordings (admins only). It can also add sentences to a transcript, so
    check the results. With a hosted speech-to-text provider the terms are sent to it with the audio.
    `settings` is replaced as a whole, so send the other settings along.
* `GET /workspaces/{id}/members`
* `POST /workspaces/{id}/invitations`
* `DELETE /workspaces/{id}/invitations/{invitation_id}`
* `PATCH /workspaces/{id}/members/{user_id}`
* `DELETE /workspaces/{id}/members/{user_id}`

`POST /workspaces` is deferred to v1.2 and must not appear in the v1 OpenAPI schema.

### 4.3 Extension (`/extension`)
* `POST /extension/connect` -> Exchange a logged-in browser session for a short-lived extension token scoped to the user's default workspace.
* `GET /extension/capabilities` -> Return supported meeting apps, capture settings, retention policy, and feature flags.
* `POST /extension/heartbeat` -> Maintain extension connection state and current active tab context.

### 4.4 Meetings (`/workspaces/{workspace_id}/meetings`)
*Notice: Meetings are nested under workspaces for explicit multi-tenant routing. Chrome extension capture is the primary v1 ingestion path; recording import and standalone web capture are secondary.*

* `GET /workspaces/{wid}/meetings` -> List meetings (supports query params `?status=completed&sort=-date`).
* `GET /workspaces/{wid}/meetings/{id}` -> Get detailed meeting (includes summary).
* `POST /workspaces/{wid}/meetings/live` -> Create a live capture session and return the meeting/session identifiers. Payload includes `client_type`, `source_app`, `source_url`, `source_title`, and visible participants when available.
* `POST /workspaces/{wid}/meetings/{id}/end` -> End a live capture session and advance the meeting toward final processing.
* `WS /workspaces/{wid}/meetings/{id}/stream` -> WebSocket connection for extension or standalone live audio streaming and real-time STT/extraction events.
* `POST /workspaces/{wid}/meetings/import/presigned-url` -> Generate a presigned upload URL for recording import fallback.
* `POST /workspaces/{wid}/meetings/import-complete` -> Confirm imported recording upload and trigger batch processing.
* `DELETE /workspaces/{wid}/meetings/{id}` -> Permanently delete the meeting, its embeddings and stored audio
  (owner or admin; `409` while it is recording).

### 4.5 Meeting Data (`/workspaces/{workspace_id}/meetings/{meeting_id}/*`)
Nested resources of a specific meeting. They are workspace-scoped like every other meeting route: the backend checks the caller's membership and that the meeting belongs to the workspace. There are no flat `/meetings/{id}` routes.

* `GET /workspaces/{wid}/meetings/{id}/transcript` -> Returns the list of `TranscriptSegments`.
* `PATCH /workspaces/{wid}/meetings/{id}/transcript/speakers/{speaker_label}` -> Rename or map diarized speaker labels.
* `GET /workspaces/{wid}/meetings/{id}/transcript/search` -> Search inside a single meeting transcript.
* `GET /workspaces/{wid}/meetings/{id}/summaries` -> List immutable summary versions with citations.
* `POST /workspaces/{wid}/meetings/{id}/summaries/regenerate` -> Queue idempotent summary regeneration without replacing the current version early.
* `PATCH /workspaces/{wid}/meetings/{id}/summaries/{summary_version_id}` -> Create a new user-edited summary version.
* `POST /workspaces/{wid}/meetings/{id}/ai-feedback` -> Store local feedback for a summary, action, or decision.
* `GET /workspaces/{wid}/meetings/{id}/action-items`
* `PATCH /workspaces/{wid}/meetings/{id}/action-items/{item_id}` -> E.g., marking complete.
* `GET /workspaces/{wid}/meetings/{id}/decisions`
* `GET /workspaces/{wid}/meetings/{id}/media-url` -> Return `{ meeting_id, media_url }`, a signed URL on the public origin (Nginx proxies the storage bucket). 404 when no recording is stored.
* `GET /workspaces/{wid}/meetings/{id}/exports/markdown` -> Generate a local UTF-8 Markdown export of current visible meeting data.
* `GET /workspaces/{wid}/meetings/{id}/status` -> HTTP polling fallback for processing status.

### 4.6 Workspace Actions and Keyword Search

* `GET /workspaces/{wid}/action-items` -> Cursor-paginated workspace action tracker with status/assignee/meeting filters.
* `GET /workspaces/{wid}/search?q=...` -> Non-LLM full-text search over meeting titles and final transcript segments.

### 4.7 AI & RAG (`/workspaces/{workspace_id}/rag`)
* `POST /workspaces/{wid}/rag/chat`
  * **Payload:** `{ "question": "What was the budget for Q3?", "meeting_ids": ["uuid-1"], "limit": 5 }` (`meeting_ids` and `limit` are optional)
  * **Response:** JSON `{ "answer": "...", "citations": [{ "meeting_id", "meeting_title", "meeting_date", "chunk_id", "text", "score", "start_time", "end_time" }] }`. Streaming (SSE) is not implemented.
* `GET /meetings/{meeting_id}/citations/{segment_id}` -> Optional citation resolver for transcript jump targets when the frontend does not already have the cited segment cached.

## 5. Extension Capture Strategy
The primary ingestion path is Chrome extension capture:
1. User joins a supported meeting app page, starting with Google Meet.
2. Extension detects the active meeting and requests explicit user action to start capture.
3. Extension creates a live meeting session: `POST /workspaces/{wid}/meetings/live`.
4. Extension opens `WS /workspaces/{wid}/meetings/{id}/stream`.
5. Extension sends 250-500ms PCM audio chunks captured from the meeting tab.
6. Extension sends available meeting context: source app, URL, visible title, start/end time, and visible participants where accessible.
7. Backend emits `transcript_interim`, `transcript_final`, `action_item_detected`, `summary_updated`, and `meeting_completed` events.
8. Final transcript segments, action items, decisions, and embeddings are persisted incrementally.

## 5.1 Standalone Web Capture Strategy
The MeetingMind console may use the same `/meetings/live` and WebSocket stream endpoints for unsupported meeting apps. This is a fallback path, not the primary v1 experience.

## 5.2 Recording Import Strategy
FastAPI can handle `UploadFile`, but for large recording imports (1GB+):
1. Client requests a Presigned URL: `POST /workspaces/{wid}/meetings/import/presigned-url`
2. Backend returns an S3/Cloud Storage URL.
3. Client uses `PUT` to upload the file directly to the storage bucket.
4. Client notifies Backend of success: `POST /workspaces/{wid}/meetings/import-complete`
5. Backend triggers the Celery batch pipeline.

## 6. Websockets

### 6.1 Status Tracking
For tracking live and imported meeting processing (`recording` <-> `paused`, then `transcribing` -> `analyzing` -> `completed`, with `failed` terminal from any processing stage):
* Prefer the live stream WebSocket for active sessions.
* For non-active views, use `WS /ws/meetings/{id}/status`.
* Fallback to HTTP Polling: `GET /meetings/{id}/status`

### 6.2 Live Streaming Mode
For real-time meeting processing:
* Connection: `WS /workspaces/{wid}/meetings/{id}/stream`
* Client Payload: Binary PCM audio chunks.
* Server Payload: JSON events for `transcript_interim`, `transcript_final`, `action_item_detected`, and `summary_updated`.

## 7. Rate Limiting
* General API: 100 req/min per IP.
* Sign-in: 5 failed attempts per 15 minutes per account and per IP, then `429` with `Retry-After`
  (`app/api/login_limit.py`). Successful sign-ins are not counted. nginx limits the request rate on top.
* LLM Endpoints (`/ai/chat`): 10 req/min per user (LLM calls are expensive).
* Implemented using FastAPI middleware (e.g., `slowapi`).

## 8. Validation
All request bodies and query parameters MUST be validated using Pydantic models. FastAPI handles this natively.

Example Pydantic Model:
```python
from pydantic import BaseModel, Field

class ChatQuery(BaseModel):
    query: str = Field(..., min_length=3, max_length=500)
    meeting_ids: list[str] | None = None
```

## 9. API Versioning
Include the version in the URL path (`/v1/`). When breaking changes are required, bump to `/v2/` rather than relying on custom headers.
