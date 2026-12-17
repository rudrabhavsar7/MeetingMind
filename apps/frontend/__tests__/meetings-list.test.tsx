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
