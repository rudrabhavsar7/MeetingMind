---
title: Demo recording checklist
---

# Demo recording checklist

For the short video or GIF in the README. Aim for 60 to 90 seconds.

## Before recording

- [ ] `make demo-up`, then `make demo-seed`. Both meetings show as completed.
- [ ] Do one throwaway run of every step below, so models are loaded and nothing is new to you.
- [ ] Check Groq quota is left (console.groq.com) and the daily meeting and question limits are not used up.
- [ ] Extension connected to the demo address; microphone allowed.
- [ ] A second person, or a second device, in a test Meet call. Use made-up content and no real names.
- [ ] Get consent from anyone whose voice or face will appear.

## Keep off screen

- [ ] Terminal output from `demo-up` (it shows the viewer password), `.env.demo` and key files.
- [ ] Your email, other browser tabs, bookmarks bar and notifications (turn on Do Not Disturb).
- [ ] The Meet link and code.
- [ ] Meetings of your own in the workspace; delete or rename test captures first.

## Script

| Time | Show | Say |
|---|---|---|
| 0:00 | Dashboard with the two committee meetings | "MeetingMind turns meetings into notes you can search." |
| 0:10 | In Meet, start capture from the side panel; speak three or four sentences with one decision and one task | "The extension records the call." |
| 0:35 | Stop; open the new meeting once it is processed (cut the wait) | "Transcript, summary, decisions and action items." |
| 0:55 | A seeded meeting: click a decision's source, then play the audio there | "Everything links back to what was said." |
| 1:10 | Ask AI: "Which reverse design did the committee select?" and open a citation | "Ask across meetings, with sources." |

## Afterwards

- [ ] Watch it once, frame by frame at any scene with a terminal or settings screen.
- [ ] Keep the GIF under 10 MB, or upload the video to the GitHub release or PR and link it.
- [ ] `make demo-down` so the public link stops working.
