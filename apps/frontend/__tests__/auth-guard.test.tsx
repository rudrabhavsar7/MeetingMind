/**
 * A full page load starts with an empty auth store; only the refresh cookie survives.
 * The guard must wait for the session to be restored before deciding to redirect.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { AxiosError, type InternalAxiosRequestConfig } from "axios";
import { StrictMode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { AuthGuard } from "@/components/auth/auth-guard";
import { apiClient } from "@/lib/api";
import { useAuthStore } from "@/stores/auth-store";

const replace = vi.fn();
const router = { replace };

vi.mock("next/navigation", () => ({
  usePathname: () => "/meetings/m1",
  useRouter: () => router,
}));

const user = { id: "u1", email: "a@example.com", full_name: "A", workspaces: [] };
let requests: string[] = [];

function serveSession(valid: boolean) {
  apiClient.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
    requests.push(`${config.method} ${config.url}`);
    const response = { config, headers: {}, statusText: "", status: valid ? 200 : 401, data: {} };
    if (!valid) throw new AxiosError("Unauthorized", "401", config, null, response);
    const data = config.url === "/auth/refresh" ? { access_token: "token", user } : user;
    return { ...response, data: { data } };
  };
}

function loadProtectedPage() {
  render(
    <StrictMode>
      <AuthGuard>
        <p>Protected page</p>
      </AuthGuard>
    </StrictMode>
  );
}

beforeEach(() => {
  requests = [];
  replace.mockClear();
  useAuthStore.setState({ user: null, isLoading: false, error: null });
});

afterEach(cleanup);

it("keeps a valid session on a full page load", async () => {
  serveSession(true);

  loadProtectedPage();

  expect(await screen.findByText("Protected page")).toBeInTheDocument();
  expect(replace).not.toHaveBeenCalled();
  expect(requests).toEqual(["post /auth/refresh", "get /auth/me"]);
});

it("redirects to login, with a way back, when the session cannot be restored", async () => {
  serveSession(false);

  loadProtectedPage();

  await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/login?next=%2Fmeetings%2Fm1"));
  expect(screen.queryByText("Protected page")).not.toBeInTheDocument();
});
