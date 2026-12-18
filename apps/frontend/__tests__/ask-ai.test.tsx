/** Ask AI must call the RAG route with its request shape and render its citations. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { AxiosError, type InternalAxiosRequestConfig } from "axios";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import SearchClient from "@/app/(app)/search/_components/search-client";
import { apiClient } from "@/lib/api";
import { useAuthStore } from "@/stores/auth-store";

let requests: { key: string; body: unknown }[] = [];
let excerpt = "";

async function fakeAdapter(config: InternalAxiosRequestConfig) {
  const key = `${config.method} ${config.url}`;
  requests.push({ key, body: JSON.parse((config.data as string) ?? "null") });
  const response = { config, headers: {}, statusText: "", request: {} };
  if (key !== "post /workspaces/w1/rag/chat") {
    throw new AxiosError("Not Found", "404", config, {}, { ...response, status: 404, data: {} });
  }
  // Shape of ChatResponse in apps/backend/app/api/v1/rag.py.
  return {
    ...response,
    status: 200,
    data: {
      answer: "You decided to keep PostgreSQL.",
      citations: [
        {
          meeting_id: "m1",
          meeting_title: "Planning call",
          meeting_date: "2026-12-16T09:00:00Z",
          chunk_id: "c1",
          text: excerpt,
          score: 0.71,
          start_time: 62.48,
          end_time: 70,
        },
      ],
    },
  };
}

describe("Ask AI page", () => {
  beforeEach(() => {
    requests = [];
    excerpt = "We will keep PostgreSQL.";
    apiClient.defaults.adapter = fakeAdapter;
    Element.prototype.scrollIntoView = () => undefined;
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

  it("shows the answer with a citation to the meeting and time", async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <SearchClient />
      </QueryClientProvider>
    );

    fireEvent.change(screen.getByLabelText("Chat input"), {
      target: { value: "What did we decide about the database?" },
    });
    fireEvent.click(screen.getByLabelText("Send message"));

    expect(await screen.findByText("You decided to keep PostgreSQL.")).toBeInTheDocument();
    expect(screen.getByText("[1] Planning call")).toBeInTheDocument();
    expect(screen.getByText(/1:02/)).toBeInTheDocument();
    expect(screen.getByText(/We will keep PostgreSQL\./, { selector: "p.italic" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open source meeting" })).toHaveAttribute("href", "/meetings/m1");
    expect(requests).toEqual([
      { key: "post /workspaces/w1/rag/chat", body: { question: "What did we decide about the database?" } },
    ]);
  });

  it.each([
    ["[SPEAKER_00] Keep it.\n[SPEAKER_01] Agreed.\n[SPEAKER_0", "“Speaker 1: Keep it. Speaker 2: Agreed.”"],
    ["[SPEAKER_00] Keep it.\n[SPEAKER_00] For now.", "“Keep it. For now.”"],
  ])("shows speaker tags readably: %s", async (text, shown) => {
    excerpt = text;
    render(
      <QueryClientProvider client={new QueryClient()}>
        <SearchClient />
      </QueryClientProvider>
    );

    fireEvent.change(screen.getByLabelText("Chat input"), { target: { value: "What did we decide?" } });
    fireEvent.click(screen.getByLabelText("Send message"));

    expect(await screen.findByText(shown, { selector: "p.italic" })).toBeInTheDocument();
  });
});
