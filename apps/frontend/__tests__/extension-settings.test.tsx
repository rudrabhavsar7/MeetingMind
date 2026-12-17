/** The retention notice must state the workspace's real policy. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import type { InternalAxiosRequestConfig } from "axios";
import { afterEach, describe, expect, it } from "vitest";

import ExtensionSettingsClient from "@/app/(app)/settings/extension/_components/extension-settings-client";
import { apiClient } from "@/lib/api";
import { useAuthStore } from "@/stores/auth-store";

function renderWithRetention(days: number | null) {
  apiClient.defaults.adapter = async (config: InternalAxiosRequestConfig) => ({
    config,
    headers: {},
    statusText: "",
    status: 200,
    data: { data: { id: "w1", name: "Team", slug: "team", raw_audio_retention_days: days } },
  });
  useAuthStore.setState({
    user: {
      id: "u1",
      email: "owner@example.test",
      full_name: "Owner",
      workspaces: [{ id: "w1", name: "Team", slug: "team", role: "owner" }],
    },
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ExtensionSettingsClient />
    </QueryClientProvider>
  );
}

describe("extension settings retention notice", () => {
  afterEach(cleanup);

  it("says audio is retained when the workspace keeps it", async () => {
    renderWithRetention(30);

    expect(await screen.findByText("Raw audio is retained")).toBeInTheDocument();
  });

  it("says audio is not retained otherwise", async () => {
    renderWithRetention(null);

    expect(await screen.findByText("Raw audio is not retained")).toBeInTheDocument();
  });
});
