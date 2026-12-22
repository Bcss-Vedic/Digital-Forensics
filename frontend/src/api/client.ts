import {
  CallLogItem,
  CaseItem,
  ContactItem,
  ConversationDetail,
  ConversationItem,
  EvidenceRecordItem,
  ExtractionItem,
  FindingItem,
  GraphData,
  InventoryBreakdown,
  TerminologyItem,
  TimelineEventItem,
} from "../types/forensics";
import { HealthResponse } from "../types/health";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api/v1";

export async function fetchHealth(): Promise<HealthResponse> {
  const response = await fetch(`${API_BASE}/health`);
  if (!response.ok) {
    throw new Error(`Health check failed with HTTP ${response.status}`);
  }
  return response.json() as Promise<HealthResponse>;
}

export async function fetchCases(): Promise<CaseItem[]> {
  const res = await fetch(`${API_BASE}/cases`);
  if (!res.ok) throw new Error(`Failed to load cases (${res.status})`);
  return res.json() as Promise<CaseItem[]>;
}

export async function createCase(payload: {
  case_number: string;
  title: string;
  description?: string;
}): Promise<CaseItem> {
  const res = await fetch(`${API_BASE}/cases`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `Failed to create case (${res.status})`);
  }
  return res.json() as Promise<CaseItem>;
}

export async function fetchCaseExtractions(caseId: string): Promise<ExtractionItem[]> {
  const res = await fetch(`${API_BASE}/cases/${caseId}/extractions`);
  if (!res.ok) throw new Error(`Failed to load extractions (${res.status})`);
  return res.json() as Promise<ExtractionItem[]>;
}

export async function uploadExtraction(
  caseId: string,
  extractionName: string,
  files: FileList
): Promise<{ extraction: ExtractionItem }> {
  const form = new FormData();
  form.append("extraction_name", extractionName);
  Array.from(files).forEach((file) => form.append("files", file));

  const res = await fetch(`${API_BASE}/cases/${caseId}/extractions`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `Upload failed (${res.status})`);
  }
  return res.json() as Promise<{ extraction: ExtractionItem }>;
}

export async function processExtraction(extractionId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/extractions/${extractionId}/process`, {
    method: "POST",
  });
  if (!res.ok) throw new Error(`Processing failed (${res.status})`);
}

export async function fetchExtractionInventory(
  extractionId: string
): Promise<InventoryBreakdown> {
  const res = await fetch(`${API_BASE}/extractions/${extractionId}/inventory`);
  if (!res.ok) throw new Error(`Inventory fetch failed (${res.status})`);
  return res.json() as Promise<InventoryBreakdown>;
}

export async function fetchEvidenceRecords(
  caseId: string,
  q?: string
): Promise<EvidenceRecordItem[]> {
  const params = new URLSearchParams({ case_id: caseId });
  if (q) params.set("q", q);
  const res = await fetch(`${API_BASE}/evidence?${params.toString()}`);
  if (!res.ok) throw new Error(`Failed to load evidence (${res.status})`);
  return res.json() as Promise<EvidenceRecordItem[]>;
}

export async function fetchConversations(
  caseId: string,
  q?: string
): Promise<ConversationItem[]> {
  const params = new URLSearchParams({ case_id: caseId });
  if (q) params.set("q", q);
  const res = await fetch(`${API_BASE}/conversations?${params.toString()}`);
  if (!res.ok) throw new Error(`Failed to load conversations (${res.status})`);
  return res.json() as Promise<ConversationItem[]>;
}

export async function fetchConversationDetail(
  conversationId: string
): Promise<ConversationDetail> {
  const res = await fetch(`${API_BASE}/conversations/${conversationId}`);
  if (!res.ok) throw new Error(`Failed to load conversation (${res.status})`);
  return res.json() as Promise<ConversationDetail>;
}

export async function fetchContacts(caseId: string, q?: string): Promise<ContactItem[]> {
  const params = new URLSearchParams({ case_id: caseId });
  if (q) params.set("q", q);
  const res = await fetch(`${API_BASE}/contacts?${params.toString()}`);
  if (!res.ok) throw new Error(`Failed to load contacts (${res.status})`);
  return res.json() as Promise<ContactItem[]>;
}

export async function fetchCalls(caseId: string, q?: string): Promise<CallLogItem[]> {
  const params = new URLSearchParams({ case_id: caseId });
  if (q) params.set("q", q);
  const res = await fetch(`${API_BASE}/calls?${params.toString()}`);
  if (!res.ok) throw new Error(`Failed to load calls (${res.status})`);
  return res.json() as Promise<CallLogItem[]>;
}

export async function askInvestigation(
  caseId: string,
  question: string
): Promise<{ processing_run_id: string; findings: FindingItem[] }> {
  const res = await fetch(`${API_BASE}/investigations/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ case_id: caseId, question }),
  });
  if (!res.ok) throw new Error(`Investigation ask failed (${res.status})`);
  return res.json();
}

export async function fetchFindings(caseId: string): Promise<FindingItem[]> {
  const res = await fetch(`${API_BASE}/findings?case_id=${caseId}`);
  if (!res.ok) throw new Error(`Failed to load findings (${res.status})`);
  return res.json();
}

export async function reviewFinding(
  findingId: string,
  decision: string,
  examinerNotes?: string
): Promise<FindingItem> {
  const res = await fetch(`${API_BASE}/findings/${findingId}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision, examiner_notes: examinerNotes }),
  });
  if (!res.ok) throw new Error(`Review failed (${res.status})`);
  return res.json();
}

export async function fetchTerminology(caseId: string): Promise<TerminologyItem[]> {
  const res = await fetch(`${API_BASE}/terminology?case_id=${caseId}`);
  if (!res.ok) throw new Error(`Failed to load terminology (${res.status})`);
  return res.json();
}

export async function reviewTerminology(
  termId: string,
  reviewStatus: string
): Promise<TerminologyItem> {
  const res = await fetch(
    `${API_BASE}/terminology/${termId}/review?review_status=${encodeURIComponent(reviewStatus)}`,
    { method: "POST" }
  );
  if (!res.ok) throw new Error(`Term review failed (${res.status})`);
  return res.json();
}

export async function runCorrelation(caseId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/cases/${caseId}/correlate`, { method: "POST" });
  if (!res.ok) throw new Error(`Correlation failed (${res.status})`);
}

export async function fetchGraph(caseId: string): Promise<GraphData> {
  const res = await fetch(`${API_BASE}/graph?case_id=${caseId}`);
  if (!res.ok) throw new Error(`Graph load failed (${res.status})`);
  return res.json();
}

export async function fetchTimeline(caseId: string): Promise<TimelineEventItem[]> {
  const res = await fetch(`${API_BASE}/timeline?case_id=${caseId}`);
  if (!res.ok) throw new Error(`Timeline load failed (${res.status})`);
  return res.json();
}

export async function generateReport(
  caseId: string
): Promise<{ report_id: string; markdown_path: string; markdown_content: string }> {
  const res = await fetch(`${API_BASE}/reports/generate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ case_id: caseId, include_pending: true, output_format: "markdown" }),
  });
  if (!res.ok) throw new Error(`Report generation failed (${res.status})`);
  return res.json();
}
