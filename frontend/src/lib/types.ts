// Shapes from docs/api.md (compliance-api). Keep in step with that contract.

export type DocumentStatus = "queued" | "processing" | "ready" | "failed";
export type RunStatus = "planning" | "plan_ready" | "running" | "completed";
export type JobStatus = "pending" | "queued" | "done" | "failed";
export type AiStatus = "covered" | "partial" | "possibly_non_compliant" | "no_evidence_found";
export type ReviewStatus = "pending" | "accepted" | "changed" | "rejected";
export type ObligationLabel = "covered" | "contradicted" | "not_found";

export interface ManualDocument {
  id: number;
  title: string;
  doc_type: string | null;
  language: string | null;
  status: DocumentStatus;
  error_code: string | null;
  created_at: string;
}

export interface Requirement {
  id: number;
  ref: string;
  topic: string;
  text: string;
  language: string;
}

export interface Counts {
  included: number;
  pending: number;
  queued: number;
  done: number;
  failed: number;
}

export interface RunSummary {
  id: number;
  request_text: string;
  status: RunStatus;
  error_code: string | null;
  created_by: string;
  created_at: string;
  counts: Counts;
}

export interface FindingSummary {
  id: number;
  ai_status: AiStatus;
  review_status: ReviewStatus;
  final_status: AiStatus | null;
  references: string[];
}

export interface RunItem {
  id: number;
  requirement_id: number;
  requirement: Requirement;
  included: boolean;
  planner_reason: string | null;
  job_status: JobStatus;
  error_code: string | null;
  attempts: number;
  finding: FindingSummary | null;
}

export interface Run extends RunSummary {
  items: RunItem[];
}

export interface Quote {
  chunk_id: number;
  quote: string;
  citation: string;
  document_title: string;
  page: number | null;
}

export interface DroppedQuote {
  obligation_idx?: number;
  chunk_id: number;
  quote: string;
  reason: string;
}

export interface Obligation {
  text: string;
  label: ObligationLabel;
  proposed_label: ObligationLabel;
  queries: string[];
  quotes: Quote[];
  dropped_quotes: DroppedQuote[];
}

export interface ReviewState {
  review_status: ReviewStatus;
  final_status: AiStatus | null;
  note: string | null;
}

export interface ReviewEvent {
  actor: string;
  before: ReviewState;
  after: ReviewState;
  at: string;
}

export interface FindingDetail {
  id: number;
  run_id: number;
  run_item_id: number;
  requirement: Requirement;
  ai_status: AiStatus;
  review_status: ReviewStatus;
  final_status: AiStatus | null;
  note: string | null;
  obligations: Obligation[];
  rationale: string;
  suggested_fix: string | null;
  model: string;
  prompt_version: string;
  trace_id: string | null;
  created_at: string;
  review_events: ReviewEvent[];
}

export interface SectionChunk {
  chunk_id: number;
  section_path: string;
  page: number | null;
  text: string;
}

export interface Section {
  found: boolean;
  reason: string | null;
  document_id: number | null;
  doc_type: string | null;
  title: string | null;
  section_path: string | null;
  context: string | null;
  truncated: boolean;
  chunks: SectionChunk[];
}
