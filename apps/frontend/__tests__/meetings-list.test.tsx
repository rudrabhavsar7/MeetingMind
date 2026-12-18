/** Recording import must be reachable from the meetings list. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import type { InternalAxiosRequestConfig } from "axios";
import { afterEach, expect, it } from "vitest";

import MeetingsPage from "@/app/(app)/meetings/page";
import { apiClient } from "@/lib/api";

afterEach(cleanup);

it("links the Import button to the import page", () => {
  apiClient.defaults.adapter = async (config: InternalAxiosRequestConfig) => ({
    config,
    headers: {},
    statusText: "",
    status: 200,
    data: { data: [], meta: { next_cursor: null, has_more: false, limit: 20 } },
  });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <MeetingsPage />
    </QueryClientProvider>
  );

  expect(screen.getByRole("link", { name: /Import/ })).toHaveAttribute("href", "/meetings/import");
});

it("shows a participant count only when participants were identified", async () => {
  const meeting = (title: string, participant_count: number) => ({
    id: title,
    title,
    status: "completed",
    source_app: null,
    started_at: "2026-12-16T09:00:00Z",
    duration_seconds: 120,
    participant_count,
  });
  apiClient.defaults.adapter = async (config: InternalAxiosRequestConfig) => ({
    config,
    headers: {},
    statusText: "",
    status: 200,
    data: { data: [meeting("Unknown", 0), meeting("Known", 3)], meta: { next_cursor: null, has_more: false, limit: 20 } },
  });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <MeetingsPage />
    </QueryClientProvider>
  );

  expect(await screen.findByText("3 participants")).toBeInTheDocument();
  expect(screen.queryByText("0 participants")).not.toBeInTheDocument();
});
