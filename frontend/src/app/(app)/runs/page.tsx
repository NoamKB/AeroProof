"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import useSWR from "swr";
import { Loader2Icon } from "lucide-react";

import { EmptyState, ErrorNote, PageHeader, Section } from "@/components/app-shell";
import { RunProgress } from "@/components/run-progress";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ApiError, errorMessage, fetcher, postJson } from "@/lib/api";
import type { Run, RunSummary } from "@/lib/types";
import { RUN_STATUS, formatTime } from "@/lib/vocabulary";

export default function RunsPage() {
  const { data, error } = useSWR<RunSummary[]>("/runs", fetcher, {
    refreshInterval: (runs) => (runs?.some((r) => r.status === "planning" || r.status === "running") ? 4000 : 0),
  });

  return (
    <>
      <PageHeader
        title="Reviews"
        description="Describe what to check. The planner proposes the requirements, you confirm the checklist, and the agent assesses each one against the manuals."
      />
      <Section>
        <NewReviewForm />
      </Section>
      <Section title="Past reviews" className="pt-2">
        {error && <ErrorNote>{errorMessage(error)}</ErrorNote>}
        {data && data.length === 0 && (
          <EmptyState title="No reviews yet">Start with a question above, for example which fuel requirements apply to IFR flights.</EmptyState>
        )}
        {data && data.length > 0 && (
          <ul className="divide-y rounded-md border bg-card">
            {data.map((run) => (
              <li key={run.id}>
                <Link
                  href={`/runs/${run.id}`}
                  className="grid gap-x-6 gap-y-2 px-5 py-4 transition-colors hover:bg-muted/60 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-magenta md:grid-cols-[minmax(0,1fr)_14rem_9rem]"
                >
                  <span className="content-text min-w-0 font-medium leading-snug">{run.request_text}</span>
                  <span className="text-sm">
                    <span className="font-medium">{RUN_STATUS[run.status]}</span>
                    {run.counts.included > 0 && <RunProgress counts={run.counts} compact />}
                  </span>
                  <span className="text-sm text-ink-soft md:text-right">{formatTime(run.created_at)}</span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Section>
    </>
  );
}

function NewReviewForm() {
  const router = useRouter();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const run = await postJson<Run>("/runs", { request_text: text.trim() });
      router.push(`/runs/${run.id}`);
    } catch (e) {
      if (e instanceof ApiError && e.code === "no_ready_documents") {
        setError("No manual is ready yet. Add a manual and wait until it is ready.");
      } else if (e instanceof ApiError && e.code === "no_requirements") {
        setError("The requirement library is empty. Import requirements first.");
      } else {
        setError(errorMessage(e));
      }
      setBusy(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="max-w-3xl rounded-md border bg-card p-5">
      <Label htmlFor="request" className="text-base font-semibold">
        What do you want to check?
      </Label>
      <Textarea
        id="request"
        dir="auto"
        value={text}
        onChange={(e) => setText(e.target.value)}
        required
        rows={3}
        placeholder="We are adding IFR to our helicopter air taxi operation. Which fuel requirements apply?"
        className="mt-3 text-[15px] leading-relaxed"
      />
      {error && (
        <div className="mt-3">
          <ErrorNote>{error}</ErrorNote>
        </div>
      )}
      <div className="mt-4 flex items-center justify-between gap-4">
        <p className="text-sm text-ink-soft">Hebrew or English. Nothing is assessed until you approve the checklist.</p>
        <Button type="submit" disabled={busy || !text.trim()}>
          {busy && <Loader2Icon className="animate-spin" aria-hidden="true" />}
          {busy ? "Planning…" : "Plan the checklist"}
        </Button>
      </div>
    </form>
  );
}
