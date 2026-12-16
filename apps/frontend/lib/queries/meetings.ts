/**
 * TanStack Query v5 hooks — meetings domain.
 * API contracts from: 02-engineering/jira-api-contracts.md
 */

import {
  useQuery,
  useMutation,
  useQueryClient,
  type UseQueryOptions,
} from "@tanstack/react-query";
import { apiClient } from "@/lib/api";
import type {
  Meeting,
  TranscriptSegment,
  ActionItem,
  Decision,
  SummaryVersion,
  PaginatedResponse,
  ApiResponse,
} from "@/types/api.types";

// ─── Query Keys ────────────────────────────────────────────────────────────

export const meetingKeys = {
  all: ["meetings"] as const,
  lists: () => [...meetingKeys.all, "list"] as const,
  list: (workspaceId: string) =>
    [...meetingKeys.lists(), workspaceId] as const,
  detail: (meetingId: string) =>
    [...meetingKeys.all, "detail", meetingId] as const,
  transcript: (meetingId: string) =>
    [...meetingKeys.all, "transcript", meetingId] as const,
  actionItems: (meetingId: string) =>
    [...meetingKeys.all, "action-items", meetingId] as const,
  decisions: (meetingId: string) =>
    [...meetingKeys.all, "decisions", meetingId] as const,
  summaries: (meetingId: string) =>
    [...meetingKeys.all, "summaries", meetingId] as const,
  media: (meetingId: string) => [...meetingKeys.all, "media", meetingId] as const,
};

// ─── Meetings List ──────────────────────────────────────────────────────────

export interface MeetingsListParams {
  workspaceId: string;
  cursor?: string;
  limit?: number;
  status?: string;
}

async function fetchMeetings(
  params: MeetingsListParams
): Promise<PaginatedResponse<Meeting>> {
  const { workspaceId, cursor, limit = 20, status } = params;
  const { data } = await apiClient.get<PaginatedResponse<Meeting>>(
    `/workspaces/${workspaceId}/meetings`,
    { params: { cursor, limit, status } }
  );
  return data;
}

export function useMeetings(
  params: MeetingsListParams,
  options?: Partial<UseQueryOptions<PaginatedResponse<Meeting>>>
) {
  return useQuery({
    queryKey: meetingKeys.list(params.workspaceId),
    queryFn: () => fetchMeetings(params),
    staleTime: 30_000,
    ...options,
  });
}

// ─── Meeting Detail ─────────────────────────────────────────────────────────

async function fetchMeeting(workspaceId: string, meetingId: string): Promise<Meeting> {
  const { data } = await apiClient.get<ApiResponse<Meeting>>(
    `/workspaces/${workspaceId}/meetings/${meetingId}`
  );
  return data.data;
}

export function useMeeting(
  meetingId: string | undefined,
  workspaceId?: string,
  options?: Partial<UseQueryOptions<Meeting>>
) {
  const wsId = workspaceId ?? "default";
  return useQuery({
    queryKey: meetingKeys.detail(meetingId ?? ""),
    queryFn: () => fetchMeeting(wsId, meetingId!),
    enabled: !!meetingId,
    staleTime: 30_000,
    ...options,
  });
}

// ─── Meeting sub-resources ──────────────────────────────────────────────────

/** Meeting data lives under its workspace; the API has no flat `/meetings/{id}` routes. */
export function meetingPath(workspaceId: string, meetingId: string): string {
  return `/workspaces/${workspaceId}/meetings/${meetingId}`;
}

/** Fields the API names differently from the UI types. */
export interface ApiAiOutput {
  assignee_name?: string | null;
  citations?: { segment_id: string }[];
}

export function fromApi<T>(item: T & ApiAiOutput): T {
  return {
    ...item,
    assignee: item.assignee_name ?? null,
    source_segment_id: item.citations?.[0]?.segment_id ?? null,
  };
}

// ─── Transcript Segments ────────────────────────────────────────────────────

async function fetchTranscriptSegments(
  workspaceId: string,
  meetingId: string
): Promise<TranscriptSegment[]> {
  const { data } = await apiClient.get<PaginatedResponse<TranscriptSegment>>(
    `${meetingPath(workspaceId, meetingId)}/transcript`,
    { params: { limit: 500 } }
  );
  return data.data;
}

export function useTranscriptSegments(
  meetingId: string | undefined,
  workspaceId: string | undefined,
  options?: Partial<UseQueryOptions<TranscriptSegment[]>>
) {
  return useQuery({
    queryKey: meetingKeys.transcript(meetingId ?? ""),
    queryFn: () => fetchTranscriptSegments(workspaceId!, meetingId!),
    enabled: !!meetingId && !!workspaceId,
    staleTime: 60_000,
    ...options,
  });
}

// ─── Action Items ───────────────────────────────────────────────────────────

async function fetchActionItems(workspaceId: string, meetingId: string): Promise<ActionItem[]> {
  const { data } = await apiClient.get<ApiResponse<(ActionItem & ApiAiOutput)[]>>(
    `${meetingPath(workspaceId, meetingId)}/action-items`
  );
  return data.data.map((item) => fromApi<ActionItem>(item));
}

export function useActionItems(
  meetingId: string | undefined,
  workspaceId: string | undefined,
  options?: Partial<UseQueryOptions<ActionItem[]>>
) {
  return useQuery({
    queryKey: meetingKeys.actionItems(meetingId ?? ""),
    queryFn: () => fetchActionItems(workspaceId!, meetingId!),
    enabled: !!meetingId && !!workspaceId,
    staleTime: 30_000,
    ...options,
  });
}

// ─── Decisions ──────────────────────────────────────────────────────────────

async function fetchDecisions(workspaceId: string, meetingId: string): Promise<Decision[]> {
  const { data } = await apiClient.get<ApiResponse<(Decision & ApiAiOutput)[]>>(
    `${meetingPath(workspaceId, meetingId)}/decisions`
  );
  return data.data.map((item) => fromApi<Decision>(item));
}

export function useDecisions(
  meetingId: string | undefined,
  workspaceId: string | undefined,
  options?: Partial<UseQueryOptions<Decision[]>>
) {
  return useQuery({
    queryKey: meetingKeys.decisions(meetingId ?? ""),
    queryFn: () => fetchDecisions(workspaceId!, meetingId!),
    enabled: !!meetingId && !!workspaceId,
    staleTime: 60_000,
    ...options,
  });
}

// ─── Recording ──────────────────────────────────────────────────────────────

/** Short-lived signed URL of the stored audio. Meetings without a recording return 404. */
export function useMediaUrl(meetingId: string | undefined, workspaceId: string | undefined) {
  return useQuery({
    queryKey: meetingKeys.media(meetingId ?? ""),
    queryFn: async () => {
      const { data } = await apiClient.get<{ media_url: string }>(
        `${meetingPath(workspaceId!, meetingId!)}/media-url`
      );
      return data.media_url;
    },
    enabled: !!meetingId && !!workspaceId,
    retry: false,
    // The URL is signed for an hour; refetching sooner would restart playback.
    staleTime: 30 * 60_000,
    refetchOnWindowFocus: false,
  });
}

// ─── Patch Action Item ──────────────────────────────────────────────────────

interface PatchActionItemPayload {
  workspaceId: string;
  meetingId: string;
  itemId: string;
  status?: "open" | "completed";
  assignee?: string | null;
  due_date?: string | null;
  text?: string;
}

async function patchActionItem(
  payload: PatchActionItemPayload
): Promise<ActionItem> {
  const { workspaceId, meetingId, itemId, ...body } = payload;
  // This route returns the item itself, without a `data` envelope.
  const { data } = await apiClient.patch<ActionItem & ApiAiOutput>(
    `${meetingPath(workspaceId, meetingId)}/action-items/${itemId}`,
    body
  );
  return fromApi<ActionItem>(data);
}

export function usePatchActionItem() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: patchActionItem,
    onMutate: async (payload) => {
      await qc.cancelQueries({ queryKey: meetingKeys.actionItems(payload.meetingId) });
      qc.setQueryData<ActionItem[]>(
        meetingKeys.actionItems(payload.meetingId),
        (prev) => prev?.map((item) => (item.id === payload.itemId ? { ...item, ...payload } : item)) ?? []
      );
    },
    onSettled: (_data, _error, variables) => {
      void qc.invalidateQueries({
        queryKey: meetingKeys.actionItems(variables.meetingId),
      });
    },
  });
}

// ─── Summary Versions ───────────────────────────────────────────────────────

async function fetchSummaryVersions(
  workspaceId: string,
  meetingId: string
): Promise<SummaryVersion[]> {
  const { data } = await apiClient.get<ApiResponse<SummaryVersion[]>>(
    `${meetingPath(workspaceId, meetingId)}/summaries`
  );
  return data.data;
}

export function useSummaryVersions(
  meetingId: string | undefined,
  workspaceId: string | undefined,
  options?: Partial<UseQueryOptions<SummaryVersion[]>>
) {
  return useQuery({
    queryKey: meetingKeys.summaries(meetingId ?? ""),
    queryFn: () => fetchSummaryVersions(workspaceId!, meetingId!),
    enabled: !!meetingId && !!workspaceId,
    staleTime: 60_000,
    ...options,
  });
}

export function useRegenerateSummary() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ workspaceId, meetingId }: { workspaceId: string; meetingId: string }) => {
      await apiClient.post(`${meetingPath(workspaceId, meetingId)}/summaries/regenerate`, {
        reason: "user_requested",
      });
    },
    onSuccess: (_data, { meetingId }) => {
      void qc.invalidateQueries({
        queryKey: meetingKeys.summaries(meetingId),
      });
      void qc.invalidateQueries({
        queryKey: meetingKeys.detail(meetingId),
      });
    },
  });
}

// ─── Soft-Delete Meeting ────────────────────────────────────────────────────

export function useDeleteMeeting() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({
      workspaceId,
      meetingId,
    }: {
      workspaceId: string;
      meetingId: string;
    }) => {
      await apiClient.delete(
        `/workspaces/${workspaceId}/meetings/${meetingId}`
      );
    },
    onSuccess: (_data, { workspaceId }) => {
      void qc.invalidateQueries({ queryKey: meetingKeys.list(workspaceId) });
    },
  });
}

// ─── Rename Speaker ────────────────────────────────────────────────────────

interface RenameSpeakerPayload {
  workspaceId: string;
  meetingId: string;
  speakerLabel: string;
  speakerName: string;
}

async function renameSpeaker(payload: RenameSpeakerPayload): Promise<void> {
  const { workspaceId, meetingId, speakerLabel, speakerName } = payload;
  await apiClient.patch(
    `${meetingPath(workspaceId, meetingId)}/transcript/speakers/${encodeURIComponent(speakerLabel)}`,
    { speaker_name: speakerName }
  );
}

export function useRenameSpeaker() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: renameSpeaker,
    onSuccess: (_data, variables) => {
      void qc.invalidateQueries({
        queryKey: meetingKeys.transcript(variables.meetingId),
      });
    },
  });
}
