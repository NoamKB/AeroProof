// The interface's words for API values, kept in one place so a status reads the same everywhere.
import type { AiStatus, DocumentStatus, JobStatus, ReviewStatus, RunStatus } from "./types";

export const AI_STATUS: Record<AiStatus, { label: string; tone: Tone }> = {
  covered: { label: "Covered", tone: "green" },
  partial: { label: "Partial", tone: "amber" },
  possibly_non_compliant: { label: "Possibly non-compliant", tone: "red" },
  no_evidence_found: { label: "No evidence found", tone: "slate" },
};

export const AI_STATUSES = Object.keys(AI_STATUS) as AiStatus[];

export type Tone = "green" | "amber" | "red" | "slate" | "magenta" | "dark";

export const REVIEW_STATUS: Record<ReviewStatus, string> = {
  pending: "Not reviewed",
  accepted: "Accepted",
  changed: "Changed",
  rejected: "Rejected",
};

export const RUN_STATUS: Record<RunStatus, string> = {
  planning: "Planning",
  plan_ready: "Checklist ready",
  running: "Assessing",
  completed: "Completed",
};

export const JOB_STATUS: Record<JobStatus, string> = {
  pending: "Not sent",
  queued: "Assessing",
  done: "Done",
  failed: "Failed",
};

export const DOCUMENT_STATUS: Record<DocumentStatus, string> = {
  queued: "Queued",
  processing: "Processing",
  ready: "Ready",
  failed: "Failed",
};

export const OBLIGATION_LABEL = {
  covered: "Covered",
  contradicted: "Contradicted",
  not_found: "Not found",
} as const;

export const ERROR_CODE: Record<string, string> = {
  api_error: "The service returned an error during the job.",
  api_unreachable: "The worker could not reach the service.",
  download_failed: "The manual could not be downloaded.",
  enqueue_failed: "The job could not be queued.",
  internal_error: "The job failed.",
  invalid_model_output: "The model's answer could not be used.",
  job_failed: "The job failed.",
  job_too_large: "The request was too large to queue.",
  model_not_configured: "The model is not configured.",
  no_extractable_text: "The manual has no extractable text.",
  no_numbered_outline: "The manual has no numbered heading outline.",
  unreadable_file: "The file could not be read.",
  unsupported_file: "The file is neither a PDF nor a DOCX.",
};

export const describeError = (code: string | null) =>
  code ? (ERROR_CODE[code] ?? code.replaceAll("_", " ")) : null;

const dateFormat = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});

export const formatTime = (iso: string) => dateFormat.format(new Date(iso));
