import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Privacy",
};

// Every statement here describes what the code does. Change it when the behaviour changes.
const SECTIONS: { title: string; points: string[] }[] = [
  {
    title: "Who is responsible",
    points: [
      "MeetingMind is self-hosted. Whoever runs this server holds the data and can access all of it; ask them about their own rules.",
    ],
  },
  {
    title: "What is stored",
    points: [
      "Your name, email address, workspace role and a hash of your password.",
      "For each meeting: the transcript with speaker labels, summaries, action items, decisions and the search index built from the transcript.",
      "The audio, only if the workspace has a retention period set. Otherwise it is deleted after transcription.",
      "Ask AI questions and answers are not saved.",
    ],
  },
  {
    title: "Where it is processed",
    points: [
      "By default speech-to-text, summaries and search run on this server, and no meeting content leaves it.",
      "The operator can instead configure an external AI provider. Then the audio, transcript text or your questions that the provider needs are sent to it. Ask the operator which applies.",
    ],
  },
  {
    title: "Capture",
    points: [
      "The browser extension records the Google Meet tab and your microphone only while you have a capture running, and sends the audio to this server.",
      "Tell the other participants before you record, and get their agreement where the law requires it.",
    ],
  },
  {
    title: "Keeping and deleting",
    points: [
      "Kept audio is deleted once it is older than the workspace's retention period, if the operator has turned the retention sweeper on. It is off until then.",
      "Deleting a meeting permanently erases its transcript, notes, search index and audio from this server. A record that someone deleted a meeting, without its contents, is kept. Backups the operator made are not changed.",
      "To have your account or a meeting erased completely, ask the operator.",
    ],
  },
  {
    title: "Cookies and tracking",
    points: [
      "One cookie keeps you signed in. There are no advertising or analytics trackers.",
    ],
  },
];

export default function PrivacyPage() {
  return (
    <main id="main-content" className="mx-auto w-full max-w-2xl space-y-8 px-6 py-12">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Privacy</h1>
        <p className="text-sm text-muted-foreground">How this MeetingMind server handles meeting data.</p>
      </header>
      {SECTIONS.map((section) => (
        <section key={section.title} className="space-y-2">
          <h2 className="text-base font-semibold">{section.title}</h2>
          <ul className="list-disc space-y-1 pl-5 text-sm leading-relaxed text-muted-foreground">
            {section.points.map((point) => (
              <li key={point}>{point}</li>
            ))}
          </ul>
        </section>
      ))}
      <Link href="/login" className="text-sm font-medium text-primary underline-offset-4 hover:underline">
        Back to sign in
      </Link>
    </main>
  );
}
