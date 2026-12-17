---
Title: MeetingMind — Scripted test meeting
Status: Living document
Owner: Arnish Mistry
---

# Scripted test meeting

A made-up team meeting with a known answer key, for comparing speech-to-text and LLM providers. All
people and facts are invented. Generate the audio offline with [Piper](https://github.com/OHF-Voice/piper1-gpl)
(voice `en_US-lessac-medium`), from the text under **Script**:

```bash
sed -n '/^## Script/,/^## Answer key/p' 06-testing/meeting-script.md | grep -vE '^(##|$)' \
  | piper -m en_US-lessac-medium.onnx --length-scale 1.2 --sentence-silence 0.95 -f meeting.wav
```

The 60 second test clip is the first 60 seconds of the same file.

## Script

Good morning everyone, and thanks for joining. This is the planning meeting for the Riverside library booking app. We have three topics today: the launch date, the database, and the accessibility review.

Let us start with the launch date. Priya reported that the room booking screen is finished, but the email reminders are still failing for about one in ten users. We talked about shipping on the third of March without reminders, or waiting two weeks. We have decided to move the launch to the seventeenth of March, so that reminders work on the first day. The library manager prefers a late launch to a broken one.

Priya, please fix the email reminder bug by Friday. I will take that. I think the problem is that the mail server rejects messages when too many are sent at once, so I will add a queue and send them in small batches.

Second topic, the database. Marcus compared two options last week. The hosted service is easy to run, but it costs more than our budget after the first year. Running our own Postgres server is cheaper and keeps member data inside the library network. So the decision is that we will run our own Postgres server. Marcus, can you set up nightly backups before the end of the month? Yes, I will set up the nightly backups and also test that we can restore one. A backup that has never been restored is not a backup.

One risk to note. The old server in the basement is eight years old. If it fails during the launch week we would lose a day. Nobody has a budget for new hardware yet, so we will watch it and raise it again next month.

Third topic, accessibility. Elena tested the app with a screen reader. The calendar view cannot be used without a mouse, and some buttons have no labels. These are serious problems for our members. We agreed that the app will not launch until the calendar works with a keyboard. Elena, please write up the list of accessibility problems and share it with the team by Wednesday. I will send the list on Wednesday, with screenshots, and I will put the most serious problems first.

There was also a question about a mobile app. Several members asked for one at the front desk. We are not going to build it this year. The website already works on phones, and we do not have the people to maintain a second product.

Before we finish, someone needs to tell the library manager about the new date. I will email the manager today and explain why we moved it. I will also update the project plan.

To summarise. The launch moves to the seventeenth of March. We will run our own Postgres server. The calendar must work with a keyboard before we launch. Priya fixes the reminders by Friday, Marcus sets up backups by the end of the month, Elena sends the accessibility list on Wednesday, and I will email the manager today. Thank you all, see you next week.

## Answer key

Decisions (4):

1. Move the launch to 17 March.
2. Run our own Postgres server.
3. Do not launch until the calendar works with a keyboard.
4. No mobile app this year.

Action items (4, plus one minor):

1. Priya: fix the email reminder bug, by Friday.
2. Marcus: set up nightly backups and test a restore, by the end of the month.
3. Elena: share the list of accessibility problems, by Wednesday.
4. Chair (unnamed): email the library manager about the new date, today.

Minor: the chair will also update the project plan.
