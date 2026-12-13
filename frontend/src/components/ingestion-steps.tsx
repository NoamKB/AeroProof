import { CheckIcon } from "lucide-react";

import { cn } from "@/lib/utils";
import { DOCUMENT_STATUS } from "@/lib/vocabulary";

// A manual's way into the search index: Uploading (this browser) → Queued → Processing → Ready (the API's
// document status). Only the step the API reports is shown as current; nothing inside a step is estimated.

export type IngestionStep = "uploading" | "queued" | "processing";

const STEPS = [
  { key: "uploading", label: "Uploading" },
  { key: "queued", label: DOCUMENT_STATUS.queued },
  { key: "processing", label: DOCUMENT_STATUS.processing },
  { key: "ready", label: DOCUMENT_STATUS.ready },
] as const;

const CAPTION: Record<IngestionStep, string> = {
  uploading: "Sending the file.",
  queued: "Waiting for the ingestion worker to pick it up.",
  processing: "Parsing, chunking, embedding and indexing the manual.",
};

export function IngestionSteps({ current }: { current: IngestionStep }) {
  const currentIndex = STEPS.findIndex((s) => s.key === current);
  return (
    <div role="status" className="space-y-1.5">
      <ol aria-label="Ingestion progress" className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs">
        {STEPS.map((step, i) => {
          const done = i < currentIndex;
          const active = i === currentIndex;
          return (
            <li key={step.key} aria-current={active ? "step" : undefined} className="flex items-center gap-1.5">
              {i > 0 && <span aria-hidden="true" className={cn("h-px w-4", done || active ? "bg-primary" : "bg-input")} />}
              <StepDot done={done} active={active} />
              <span className={cn(active ? "font-semibold text-foreground" : done ? "text-foreground" : "text-ink-soft")}>
                {step.key === "uploading" && done ? "Uploaded" : step.label}
              </span>
            </li>
          );
        })}
      </ol>
      <p className="text-xs text-ink-soft">{CAPTION[current]}</p>
    </div>
  );
}

function StepDot({ done, active }: { done: boolean; active: boolean }) {
  if (done) {
    return (
      <span aria-hidden="true" className="flex h-3.5 w-3.5 items-center justify-center rounded-full bg-primary text-primary-foreground">
        <CheckIcon className="h-2.5 w-2.5" strokeWidth={3} />
      </span>
    );
  }
  if (active) {
    // The same live signal as the run page's planning card
    return (
      <span aria-hidden="true" className="relative flex h-3.5 w-3.5 items-center justify-center">
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-magenta opacity-60" />
        <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-magenta" />
      </span>
    );
  }
  return <span aria-hidden="true" className="h-3.5 w-3.5 rounded-full border border-input bg-card" />;
}
