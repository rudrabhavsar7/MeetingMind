# Deploying MeetingMind

Self-hosted with local AI is the default: `make up` (see [05-devops/docker.md](05-devops/docker.md)).
This page covers the opt-in public demo.

## Laptop demo (Cloudflare Tunnel)

Your laptop runs the stack and a Cloudflare Tunnel gives it a temporary public HTTPS address. It costs
nothing and needs no Cloudflare account.

**Meeting audio, transcripts and questions are sent to Groq, and anyone with the link and the viewer
password can read everything in the demo workspace.** Put only synthetic or public recordings in it.

### What you need

- Docker with Compose 2.24 or newer, and `openssl`.
- A Groq API key (free tier).

### Start

```bash
make demo-up
```

The first run creates `.env.demo` (gitignored, mode 600) with fresh secrets and stops, because the key is
missing. Set these two variables in it and run `make demo-up` again:

```
MEETINGMIND_STT_API_KEY=
MEETINGMIND_LLM_API_KEY=
```

To keep the key outside the repository instead, put them in another file and run
`DEMO_KEYS_FILE=/path/to/keys.env make demo-up` (pass it to the other `demo-` commands too).

`make demo-up` builds from your checkout, so it stops if the checkout is behind `origin/main`; run `git pull` first
(`DEMO_ALLOW_STALE=1` overrides). It prints the commit it built from.

It prints the public address once it has checked that it works (this has taken 7 to 11 minutes), both account names and where their passwords are. Passwords are never
printed.

| Account | Can | Password variable in `.env.demo` |
|---|---|---|
| `viewer@meetingmind.local` | Browse meetings, play recordings, Ask AI. Nothing else. | `MEETINGMIND_DEMO_VIEWER_PASSWORD` |
| `admin@meetingmind.local` | Everything, including capture and import. Do not share it. | `MEETINGMIND_SEED_ADMIN_PASSWORD` |

The demo is its own Compose project (`meetingmind-demo`) with its own data, so it can run beside a
`make up` stack and never shows that stack's meetings. It also listens on `http://localhost:8088`
(`MEETINGMIND_DEMO_HTTP_PORT`), on loopback only.

### Sample meetings

```bash
make demo-seed    # with the demo running
```

Downloads two US government committee recordings, imports them and lets the pipeline produce the
transcripts, summaries, decisions and action items. Sources: [06-testing/demo-content.md](06-testing/demo-content.md).
It counts against the daily meeting limit and Groq's quota. Safe to run again.

### The Chrome extension

In the side panel's server settings enter `<public address>/api/v1`, allow the permission Chrome asks
for, and sign in with the admin account. A quick tunnel's address changes every time the tunnel starts,
so set it again after each restart.

### What protects it

- Only nginx is reachable through the tunnel: `cloudflared` is on a network with nothing else on it.
- No open sign-up. New accounts need an invitation.
- The viewer account is refused every change, on every route.
- Per visitor, per minute: 10 sign-ins, 6 live captures, 6 imports, 10 questions (bursts of 5 more).
- Per day, for everyone together: 20 meetings and 60 questions, to stay inside Groq's free tier.
- Request bodies: 1 MB for the API, under 100 MB for uploads.
- API docs, the worker ping and password reset are not served.

### Settings

| Variable in `.env.demo` | Default | Meaning |
|---|---|---|
| `MEETINGMIND_DEMO_DAILY_MEETING_LIMIT` | 20 | Meetings a day |
| `MEETINGMIND_DEMO_DAILY_QUESTION_LIMIT` | 60 | Ask AI questions a day |
| `MEETINGMIND_LLM_CHAT_MODEL` | `openai/gpt-oss-120b` | Model for Ask AI |
| `MEETINGMIND_DEMO_HTTP_PORT` | 8088 | Local port |

Recordings are kept for playback until you delete the demo's data. (The workspace's retention period only
switches keeping on: nothing expires recordings yet.)

### Stop

```bash
make demo-url      # the current address, checked
make demo-down     # the data is kept
docker compose -p meetingmind-demo down -v     # also deletes the demo's data
```

### Optional: a fixed address (named tunnel)

With a domain on a Cloudflare account, create a tunnel in the Cloudflare dashboard with a public hostname
pointing to `http://nginx:80`, then set in `.env.demo`:

```
MEETINGMIND_DEMO_TUNNEL_TOKEN=<the tunnel's token>
MEETINGMIND_PUBLIC_URL=https://demo.example.com
MEETINGMIND_CORS_ORIGINS=https://demo.example.com
```

`make demo-up` then uses it instead of a quick tunnel. This path has not been tested: it needs a domain.

### Problems

See [05-devops/RUNBOOK.md](05-devops/RUNBOOK.md), "Public demo".
