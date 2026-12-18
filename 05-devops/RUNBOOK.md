---
title: Operations runbook
status: draft
---

# Runbook

Settings are listed in [docker.md](docker.md), "Retries and recovery"; measurements in
[celery-reliability.md](celery-reliability.md).

## The visibility-timeout tradeoff

Redis holds a task as "unacknowledged" while a worker runs it. If the whole worker container dies,
nothing hands the task back until the **visibility timeout** passes. But Redis cannot tell a dead
worker from a slow one: a task that runs longer than the timeout is started a second time.

So one number sets both limits:

| Setting | Default | Lower it | Raise it |
|---|---|---|---|
| `MEETINGMIND_TASK_TIME_LIMIT_SECONDS` (longest a task may run) | 7200 (2 h) | long recordings are killed before they finish | longer recordings can be processed |
| `MEETINGMIND_TASK_VISIBILITY_TIMEOUT_SECONDS` (wait before redelivery) | 10800 (3 h) | a killed container recovers sooner | a killed container recovers later |

The visibility timeout is forced to at least the time limit plus 60 s, so faster recovery means
allowing only shorter tasks. With the defaults, work lost with a container can wait **about three
hours**. Measured at a 360 s timeout: recovered 415 s after the kill. A single worker *process*
crashing does not wait; its task is redelivered within a second.

Choose the time limit from your longest recording and your hardware: transcription on CPU is the
slowest step. Set the visibility timeout somewhat above it.

The sweeper restarts stalled processing only after the visibility timeout plus 600 s.

## Recover a meeting without waiting

If a worker container was killed and a meeting is stuck `transcribing` or `analyzing`, queue it
again by hand (live capture; `M` is the meeting id, `W` the workspace id):

```bash
docker compose exec api python -c "from app.tasks.pipeline import build_live_processing_chain as c; c('M','W').apply_async()"
```

This is safe to repeat: stages replace or skip their rows. When the original task is redelivered
later, it can add one more summary version.

## Upgrading an install that has old meetings

The first sweep acts on meetings that are already stuck, and finishing one deletes its raw audio
unless it is retained. That cannot be undone, so look first:

1. Set `MEETINGMIND_SWEEPER_DRY_RUN=true` in `.env`, then upgrade.
2. After a few minutes: `docker compose logs worker | grep "DRY RUN"`. Each line names the meeting,
   what would happen and whether its audio would be deleted.
3. To keep a recording, set retention for that meeting or delete it before going on.
4. Set `MEETINGMIND_SWEEPER_DRY_RUN=false` and run `docker compose up -d worker`.

Dry run only silences the sweeper. Tasks already queued in Redis still run.

## Public demo

Setup and what it protects: [DEPLOYMENT.md](../DEPLOYMENT.md). Commands below use:

```bash
demo() { docker compose -p meetingmind-demo "$@"; }
```

| Task | Command |
|---|---|
| Start, or repair after a restart | `make demo-up` (safe to repeat) |
| Stop | `make demo-down` |
| New viewer password (signs the old sessions out) | `make demo-rotate-password` |
| Current address | `grep ^MEETINGMIND_PUBLIC_URL= .env.demo` |
| Logs | `demo logs -f api worker nginx cloudflared` |

A viewer who is already signed in keeps access for up to 15 minutes after a rotation (the life of an
access token). To cut everyone off at once, `make demo-down`.

### The address stopped working

A quick tunnel gets a **new** address whenever `cloudflared` restarts (reboot, Docker restart, crash), and
the API still holds the old one.

1. `make demo-up`: it reads the newest address, stores it and restarts the API and worker.
2. Send the new address to viewers and set it again in the extension.

If it still fails:

| Symptom | Check |
|---|---|
| Name does not resolve | New names take up to a minute. Try another network or `dig +short <name> @1.1.1.1`. |
| Cloudflare error 1033 or 530 | `demo logs cloudflared`: it is not connected. Some networks block it; try a phone hotspot. |
| 502 | `demo ps`: a service is unhealthy. `demo logs <service>`. |
| 429 "Too many requests" | The per-visitor limit. Wait a minute. |
| "Demo limit reached" | The daily cap. It resets at 00:00 UTC. |
| Upload or playback fails, pages work | The stored address is stale: `make demo-up`. |
| Meetings fail after transcription | Groq's free-tier limit or key: `demo logs worker`. |

Cloudflare offers quick tunnels for testing, with no uptime promise. Do not rely on one for anything but a
live demonstration.
