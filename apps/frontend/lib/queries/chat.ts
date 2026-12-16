/**
 * TanStack Query v5 hooks — Ask AI / RAG chat (MM-604 / MM-605).
 * API contracts from: 02-engineering/jira-api-contracts.md (MM-603)
 */

import { useMutation } from "@tanstack/react-query";
import { apiClient } from "@/lib/api";
import type { Citation } from "@/types/api.types";

// ─── Types ─────────────────────────────────────────────────────────────────

export interface AskAIRequest {
  workspaceId: string;
  query: string;
}

export interface AskAIResponse {
  answer: string;
  citations: Citation[];
}

/** ChatResponse as apps/backend/app/api/v1/rag.py returns it. */
interface RagChatResponse {
  answer: string;
  citations: {
    meeting_id: string;
    meeting_title: string;
    meeting_date: string;
    text: string;
    start_time: number;
  }[];
}

// ─── Ask AI Mutation ────────────────────────────────────────────────────────

async function askAI({ workspaceId, query }: AskAIRequest): Promise<AskAIResponse> {
  const { data } = await apiClient.post<RagChatResponse>(
    `/workspaces/${workspaceId}/rag/chat`,
    { question: query }
  );
  return {
    answer: data.answer,
    citations: data.citations.map((citation, i) => ({
      index: i + 1,
      meeting_id: citation.meeting_id,
      meeting_title: citation.meeting_title,
      meeting_date: citation.meeting_date,
      segment_text: citation.text,
      start_time: citation.start_time,
    })),
  };
}

export function useAskAI() {
  return useMutation({
    mutationFn: askAI,
  });
}
