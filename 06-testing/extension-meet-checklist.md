---
Title: MeetingMind — Manual test: Chrome extension on a real Google Meet call
Status: Ready to run
Owner: Arnish Mistry
Dependencies: 04-backend/realtime-protocol.md, 05-devops/docker.md, apps/backend/scripts/e2e_live_capture.py
---

# Extension + Google Meet test checklist

The server side of this flow passes with a simulated client. The **real extension, real Chrome
capture, real microphone and the web console have not been tested**; that is what this list is for.
Run it from `enhance/v1` once `fix/e2e-blockers` and this PR are both merged (or from a local merge of the two). Tell everyone on the call that it is being recorded.

## 0. Start the stack

```bash
git switch enhance/v1 && git pull
make env                      # creates .env with secrets; prints the admin password
# Only if Postgres or Redis already run on this machine (they do on the dev laptop):
sed -i 's/^MEETINGMIND_DEV_PORT_POSTGRES=.*/MEETINGMIND_DEV_PORT_POSTGRES=15432/; s/^MEETINGMIND_DEV_PORT_REDIS=.*/MEETINGMIND_DEV_PORT_REDIS=16379/' .env
make up                       # first run downloads about 1.6 GB of models
```

- [ ] `make ps`: all services healthy, one-shot services `Exited (0)`
- [ ] `curl -s http://localhost:8000/api/v1/health/ready` shows database, redis, storage `ok`
- [ ] http://localhost opens and you can sign in as `admin@meetingmind.local`

## 1. Load the extension

```bash
cd apps/extension && npm ci && npm run build
```

- [ ] `chrome://extensions` → Developer mode → **Load unpacked** → `apps/extension/dist` (Chrome 116+)
- [ ] Join a Meet call, then click the MeetingMind toolbar icon **on that tab** (this grants tab capture)
- [ ] The side panel opens

## 2. Sign in from the extension

Server URL stays `http://localhost:8000/api/v1`.

- [ ] Try **Connect to MeetingMind** (signs in through the console). Note whether it works: untested
- [ ] If not, paste a token ("Or paste JWT token manually"). It expires after **15 minutes**, so
      start capturing soon after saving it:

```bash
curl -s http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d "{\"email\":\"admin@meetingmind.local\",\"password\":\"$(grep '^MEETINGMIND_SEED_ADMIN_PASSWORD=' .env | cut -d= -f2-)\"}" \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["data"]["access_token"])'
```

## 3. Capture

Have a second person (or a phone as a second participant) on the call, so both audio paths are tested.
Keep `docker compose logs -f api worker` open.

- [ ] **Start Capture** succeeds; allow the microphone when asked
- [ ] You still hear the other participants (tab audio must stay audible)
- [ ] The level meter moves when **you** speak and when **they** speak
- [ ] Say a few checkable things: a decision ("we will ship on Friday"), a task with a name
      ("Priya sends the notes"), and one unusual word
- [ ] **Pause**, say something, **Resume**: the paused sentence must not appear later
- [ ] Close and reopen the side panel: capture keeps running
- [ ] Network blip: `docker compose restart api`. The error clears, capture reconnects, and the
      api log shows no `Client reported lost audio`
- [ ] Long outage: `docker compose stop api`, wait 90 s, `docker compose start api`. It reconnects,
      the log shows `Client reported lost audio`, and the panel tells you audio is missing
      (note it if the panel says nothing)
- [ ] Run at least 20 minutes once, to cross the 15-minute stream-token lifetime
- [ ] **Stop** succeeds on the first try

## 4. Check the result

In the console, open the meeting:

- [ ] Status goes processing → completed (pipeline progress updates without reloading)
- [ ] Transcript contains both speakers' sentences, including what was said around the reconnects
- [ ] The paused sentence is absent
- [ ] Summary is about this call (it is not "Summary generation failed")
- [ ] Action items and decisions: note which are right, wrong or invented
- [ ] Search/ask for your unusual word: the answer cites this meeting
- [ ] Audio playback: note whether it works (untested)

If a meeting fails, collect `docker compose logs api worker --since 30m` and the meeting id.

## Known issues, not test failures

- No live transcript during the call; processing starts at Stop.
- Every speaker is `SPEAKER_00` (diarization is off; it needs a Hugging Face token).
- The default LLM (`llama3.2:1b`) is small: expect vague or partly wrong summaries.
- Action items, decisions and summaries carry no transcript citations yet, although the
  data dictionary requires them.
- `meetings.current_summary_version_id` stays empty after processing.
- The extension's presence calls (`/extension/presence/...`) have no backend route and return 404.
- A meeting whose Stop never arrives stays `recording` (reconciliation job is planned, Phase 4).

## Repeat the simulated test

With the stack up (needs `ffmpeg`, Python with `httpx` and `websockets`, and any speech clip):

```bash
export MM_EMAIL=admin@meetingmind.local MM_PASSWORD="$(grep '^MEETINGMIND_SEED_ADMIN_PASSWORD=' .env | cut -d= -f2-)"
python apps/backend/scripts/e2e_live_capture.py --audio clip.mp3 --expect nation,liberty
#   --drop-after 20   reconnect mid-stream      --gap 40:47   lost audio
```
