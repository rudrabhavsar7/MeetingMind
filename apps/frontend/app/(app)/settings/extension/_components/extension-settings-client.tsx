"use client";

import {
  Puzzle,
  CheckCircle2,
  XCircle,
  ExternalLink,
  Shield,
  Info,
  Building2,
} from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import { useWorkspaceDetail } from "@/lib/queries/workspace";
import { useAuthStore } from "@/stores/auth-store";

type ConnectionStatus = "connected" | "disconnected" | "pending";

const INSTALL_GUIDE_URL = "https://github.com/rudrabhavsar7/MeetingMind/blob/main/apps/extension/README.md";

export default function ExtensionSettingsClient() {
  const { user } = useAuthStore();
  // v1: one fixed default workspace per deployment (ADR 010) — no switching
  const defaultWorkspace = user?.workspaces?.[0];

  // In a real implementation, connection status comes from the extension heartbeat API
  const status: ConnectionStatus = "disconnected" as ConnectionStatus;
  const { data: workspace } = useWorkspaceDetail(defaultWorkspace?.id);
  const retainAudio = workspace?.raw_audio_retention_days != null;

  const isConnected = status === "connected";

  return (
    <div className="space-y-6 max-w-2xl">
      {/* Connection Status Card */}
      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-muted">
                <Puzzle className="h-5 w-5 text-muted-foreground" />
              </div>
              <div>
                <CardTitle className="text-base">Chrome Extension</CardTitle>
                <CardDescription>MeetingMind Capture for Chrome</CardDescription>
              </div>
            </div>
            <span
              className={cn(
                "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium",
                isConnected
                  ? "bg-primary/10 text-primary"
                  : "bg-muted text-muted-foreground"
              )}
            >
              {isConnected ? (
                <CheckCircle2 className="h-3.5 w-3.5" />
              ) : (
                <XCircle className="h-3.5 w-3.5" />
              )}
              {isConnected ? "Connected" : "Not connected"}
            </span>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {isConnected ? (
            <div className="rounded-lg border border-primary/20 bg-primary/5 p-4 space-y-2">
              <p className="text-sm font-medium text-foreground">Extension is connected</p>
              <p className="text-xs text-muted-foreground">
                Open the MeetingMind extension in Chrome to start capturing meetings.
              </p>
              <Button variant="outline" size="sm" className="gap-2 mt-2">
                <ExternalLink className="h-3.5 w-3.5" />
                Open Extension
              </Button>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="rounded-lg border border-border bg-muted/30 p-4 space-y-3">
                <p className="text-sm text-foreground font-medium">Get started in 2 steps</p>
                <ol className="space-y-2 text-sm text-muted-foreground list-none">
                  <li className="flex gap-2.5">
                    <span className="flex-shrink-0 flex h-5 w-5 items-center justify-center rounded-full bg-primary/20 text-[10px] font-bold text-primary">1</span>
                    <span>
                      The extension is not in the Chrome Web Store yet. Build it from the source code and load it
                      unpacked (developer mode in <code>chrome://extensions</code>).
                    </span>
                  </li>
                  <li className="flex gap-2.5">
                    <span className="flex-shrink-0 flex h-5 w-5 items-center justify-center rounded-full bg-primary/20 text-[10px] font-bold text-primary">2</span>
                    <span>Open the extension, set this server&apos;s address in its settings, and choose Connect to MeetingMind.</span>
                  </li>
                </ol>
              </div>
              <a
                href={INSTALL_GUIDE_URL}
                target="_blank"
                rel="noreferrer"
                className={cn(buttonVariants(), "gap-2 w-full sm:w-auto")}
              >
                <ExternalLink className="h-4 w-4" />
                Installation instructions
              </a>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Default Workspace — v1: fixed, no switching (ADR 010) */}
      <Card>
        <CardHeader>
          <div className="flex items-center gap-2">
            <Building2 className="h-4 w-4 text-muted-foreground" />
            <CardTitle className="text-base">Default Workspace</CardTitle>
          </div>
          <CardDescription>
            In v1, all captures go to your deployment&apos;s single default workspace.
            Workspace switching is not available in this release.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="rounded-lg border border-border bg-muted/20 px-4 py-3">
            <p className="text-sm font-medium text-foreground">
              {defaultWorkspace?.name ?? "Default Workspace"}
            </p>
            <p className="text-xs text-muted-foreground mt-0.5">
              Role: <span className="capitalize">{defaultWorkspace?.role ?? "member"}</span>
            </p>
          </div>
        </CardContent>
      </Card>

      {/* Audio Retention Policy */}
      <Card>
        <CardHeader>
          <div className="flex items-center gap-2">
            <Shield className="h-4 w-4 text-muted-foreground" />
            <CardTitle className="text-base">Raw Audio Retention</CardTitle>
          </div>
          <CardDescription>
            Workspace-level policy set by your administrator.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {workspace && <div className={cn(
            "rounded-lg border p-4 flex items-start gap-3",
            retainAudio ? "border-amber-500/30 bg-amber-500/5" : "border-border bg-muted/20"
          )}>
            <Info className={cn("h-4 w-4 flex-shrink-0 mt-0.5", retainAudio ? "text-amber-500" : "text-muted-foreground")} />
            <div>
              <p className="text-sm font-medium text-foreground">
                {retainAudio ? "Raw audio is retained" : "Raw audio is not retained"}
              </p>
              <p className="text-xs text-muted-foreground mt-0.5">
                {retainAudio
                  ? "Captured audio files are stored securely on your infrastructure for the configured retention period."
                  : "Only transcripts and AI-generated insights are stored. Raw audio is discarded immediately after transcription."}
              </p>
            </div>
          </div>}
          <p className="text-xs text-muted-foreground mt-3">
            To change this policy, contact your workspace administrator or visit{" "}
            <a href="/settings/workspace" className="text-primary hover:underline">
              Workspace Settings
            </a>
            .
          </p>
        </CardContent>
      </Card>

      {/* Supported Meeting Apps */}
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Supported Meeting Apps</CardTitle>
          <CardDescription>Apps the extension can detect and capture.</CardDescription>
        </CardHeader>
        <CardContent>
          <ul className="divide-y divide-border">
            {[
              { name: "Google Meet", status: "Supported", badge: "bg-primary/10 text-primary" },
              { name: "Zoom Web", status: "Coming soon", badge: "bg-muted text-muted-foreground" },
              { name: "Microsoft Teams Web", status: "Coming soon", badge: "bg-muted text-muted-foreground" },
            ].map(({ name, status: s, badge }) => (
              <li key={name} className="flex items-center justify-between py-3">
                <span className="text-sm text-foreground">{name}</span>
                <span className={cn("rounded-full px-2 py-0.5 text-[11px] font-medium", badge)}>
                  {s}
                </span>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}
