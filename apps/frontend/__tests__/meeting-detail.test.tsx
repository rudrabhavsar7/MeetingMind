/**
 * The meeting page must load its data from the routes the backend really serves.
 *
 * The fake API below answers only those routes and returns 404 for anything else,
 * with response bodies shaped like the Pydantic schemas in apps/backend/app/schemas.
 * The same paths are pinned on the backend in tests/api/test_frontend_routes.py.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AxiosError, type InternalAxiosRequestConfig } from "axios";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import MeetingDetailClient from "@/app/(app)/meetings/[id]/_components/meeting-detail-client";
import { apiClient } from "@/lib/api";
import { useAuthStore } from "@/stores/auth-store";

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "m1" }),
  useRouter: () => ({ push: vi.fn() }),
}));

// jsdom has no layout, so the real virtualizer would render zero transcript rows.
vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: ({ count }: { count: number }) => ({
    getTotalSize: () => count * 80,
    getVirtualItems: () =>
      Array.from({ length: count }, (_, index) => ({ index, key: index, start: index * 80 })),
    measureElement: () => undefined,
    scrollToIndex: () => undefined,
  }),
}));

const BASE = "/workspaces/w1/meetings/m1";
const citation = { segment_id: "s1", start_time: 0, end_time: 4 };

const responses: Record<string, unknown> = {
  [`get ${BASE}`]: {
    data: {
      id: "m1",
      workspace_id: "w1",
      title: "Planning call",
      status: "completed",
      source_app: "google_meet",
      source_url: "https://meet.google.com/abc-defg-hij",
      duration_seconds: 206,
      participant_count: 2,
      started_at: "2026-12-16T09:00:00Z",
      ended_at: "2026-12-16T09:04:00Z",
    },
  },
  [`get ${BASE}/transcript`]: {
    data: [
      {
        id: "s1",
        speaker_label: "SPEAKER_00",
        speaker_name: null,
        start_time: 0,
        end_time: 4,
        text: "We ship the importer on Friday.",
        is_final: true,
      },
    ],
  },
  [`get ${BASE}/action-items`]: {
    data: [
      {
        id: "a1",
        meeting_id: "m1",
        text: "Write the release notes",
        assignee_name: "Priya",
        due_date: null,
        status: "open",
        citations: [citation],
      },
    ],
  },
  [`get ${BASE}/decisions`]: {
    data: [
      {
        id: "d1",
        meeting_id: "m1",
        title: "Release date",
        text: "Release on Friday",
        citations: [citation],
      },
    ],
  },
  [`get ${BASE}/summaries`]: {
    data: [
      {
        id: "v1",
        meeting_id: "m1",
        version: 1,
        kind: "final",
        status: "current",
        executive_summary: "The team agreed the release plan.",
        key_points: ["Importer ships Friday"],
        citations: [],
      },
    ],
  },
  [`get ${BASE}/media-url`]: { meeting_id: "m1", media_url: "http://localhost/meetingmind/audio.wav?X" },
  [`patch ${BASE}/action-items/a1`]: {
    id: "a1",
    text: "Write the release notes",
    status: "completed",
    citations: [],
  },
  [`post ${BASE}/summaries/regenerate`]: { data: { meeting_id: "m1", status: "queued" } },
};

let requests: { key: string; body: unknown }[] = [];
let notFound: string[] = [];

async function fakeAdapter(config: InternalAxiosRequestConfig) {
  const key = `${config.method} ${config.url}`;
  requests.push({ key, body: config.data ? JSON.parse(config.data as string) : undefined });
  const response = { config, headers: {}, statusText: "", request: {} };
  if (!(key in responses)) {
    notFound.push(key);
    throw new AxiosError("Not Found", "404", config, {}, { ...response, status: 404, data: {} });
  }
  return { ...response, status: 200, data: responses[key] };
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MeetingDetailClient />
    </QueryClientProvider>
  );
}

describe("meeting detail page", () => {
  beforeEach(() => {
    requests = [];
    notFound = [];
    apiClient.defaults.adapter = fakeAdapter;
    useAuthStore.setState({
      user: {
        id: "u1",
        email: "owner@example.test",
        full_name: "Owner",
        workspaces: [{ id: "w1", name: "Team", slug: "team", role: "owner" }],
      },
    });
  });

  afterEach(cleanup);

  it("shows the transcript, summary, action items and decisions", async () => {
    renderPage();

    expect(await screen.findByText("We ship the importer on Friday.")).toBeInTheDocument();
    expect(await screen.findByText("The team agreed the release plan.")).toBeInTheDocument();
    expect(screen.getByText("Importer ships Friday")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Action/ }));
    expect(await screen.findByText("Write the release notes")).toBeInTheDocument();
    expect(screen.getByText("→ Priya")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Source/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Decisions/ }));
    expect(await screen.findByText("Release on Friday")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /View in transcript/ })).toBeInTheDocument();

    expect(notFound).toEqual([]);
  });

  it("warns that deleting is permanent and says why a delete was refused", async () => {
    apiClient.defaults.adapter = async (config) => {
      if (config.method !== "delete") return fakeAdapter(config);
      const response = { config, headers: {}, statusText: "", request: {}, status: 409 };
      const data = { detail: "This meeting is still recording. Stop the capture, then delete it." };
      throw new AxiosError("Conflict", "409", config, {}, { ...response, data });
    };
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Delete meeting" }));
    expect(screen.getByText(/search index and recording. It cannot be undone/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    expect(await screen.findByText(/still recording. Stop the capture/)).toBeInTheDocument();
  });

  it("hides the participant count when nobody was identified", async () => {
    const key = `get ${BASE}`;
    const saved = responses[key];
    responses[key] = { data: { ...(saved as { data: object }).data, participant_count: 0 } };
    try {
      renderPage();

      const duration = await screen.findByText("3m 26s", { exact: false });
      expect(duration.parentElement).not.toHaveTextContent(/participants|0/);
    } finally {
      responses[key] = saved;
    }
  });

  it.each([
    [["SPEAKER_00", "SPEAKER_01"], ["Speaker 1", "Speaker 2"]],
    [["SPEAKER_00", "SPEAKER_00"], []],
  ])("labels transcript speakers only when there are several: %s", async (tags, badges) => {
    const key = `get ${BASE}/transcript`;
    const saved = responses[key];
    const [segment] = (saved as { data: object[] }).data;
    responses[key] = {
      data: tags.map((speaker_label, i) => ({ ...segment, id: `s${i}`, speaker_label, text: `Line ${i}.` })),
    };
    try {
      renderPage();

      expect(await screen.findByText("Line 1.")).toBeInTheDocument();
      expect(screen.queryAllByTitle("Click to rename speaker").map((badge) => badge.textContent)).toEqual(badges);
      expect(screen.queryByText(/SPEAKER_/)).not.toBeInTheDocument();
    } finally {
      responses[key] = saved;
    }
  });

  it("says why a silent meeting failed", async () => {
    const key = `get ${BASE}`;
    const saved = responses[key];
    responses[key] = {
      data: { ...(saved as { data: object }).data, status: "failed", last_error_code: "EMPTY_TRANSCRIPT" },
    };
    try {
      renderPage();

      expect(await screen.findByRole("alert")).toHaveTextContent("No speech was detected in this recording");
    } finally {
      responses[key] = saved;
    }
  });

  it("plays the stored recording, not the meeting app URL", async () => {
    renderPage();

    const player = await screen.findByLabelText("Meeting recording");

    expect(player).toHaveAttribute("src", "http://localhost/meetingmind/audio.wav?X");
  });

  it("shows no player when the meeting has no recording", async () => {
    const key = `get ${BASE}/media-url`;
    const saved = responses[key];
    delete responses[key];
    try {
      renderPage();
      await screen.findByText("The team agreed the release plan.");
      await waitFor(() => expect(notFound).toEqual([key]));

      expect(screen.queryByLabelText("Meeting recording")).not.toBeInTheDocument();
    } finally {
      responses[key] = saved;
    }
  });

  it("completes an action item and regenerates the summary on the same routes", async () => {
    renderPage();
    await screen.findByText("The team agreed the release plan.");

    fireEvent.click(screen.getByRole("button", { name: "Regenerate" }));
    fireEvent.click(screen.getByRole("tab", { name: /Action/ }));
    fireEvent.click(await screen.findByRole("button", { name: /Mark complete/ }));

    await waitFor(() => {
      expect(requests).toContainEqual({
        key: `patch ${BASE}/action-items/a1`,
        body: { status: "completed" },
      });
      // FastAPI rejects a body-less POST here with 422, so an object must be sent.
      expect(requests).toContainEqual({
        key: `post ${BASE}/summaries/regenerate`,
        body: { reason: "user_requested" },
      });
    });
    expect(notFound).toEqual([]);
  });
});
