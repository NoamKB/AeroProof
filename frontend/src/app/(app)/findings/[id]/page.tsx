"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import useSWR, { type KeyedMutator } from "swr";
import { toast } from "sonner";

import { ErrorNote, PageHeader, Section } from "@/components/app-shell";
import { AiStatusLamp, FinalStatus, Lamp } from "@/components/lamp";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ApiError, errorMessage, fetcher, postJson } from "@/lib/api";
import type { AiStatus, FindingDetail, Obligation, Quote, ReviewEvent, Section as ManualSection } from "@/lib/types";
import { AI_STATUS, AI_STATUSES, OBLIGATION_LABEL, REVIEW_STATUS, formatTime } from "@/lib/vocabulary";
import { cn } from "@/lib/utils";

type Selected = { chunkId: number; quote: string } | null;

const LABEL_TONE = { covered: "green", contradicted: "red", not_found: "slate" } as const;

export default function FindingPage() {
  const { id } = useParams<{ id: string }>();
  const { data: finding, error, mutate } = useSWR<FindingDetail>(`/findings/${id}`, fetcher);
  const [chosen, setChosen] = useState<Selected>(null);

  if (error) {
    return (
      <Section>
        <ErrorNote>{error instanceof ApiError && error.status === 404 ? "This finding does not exist." : errorMessage(error)}</ErrorNote>
      </Section>
    );
  }
  if (!finding) return <Section><p className="text-sm text-ink-soft">Loading the finding…</p></Section>;

  // Until a citation is chosen, show the section of the first verified quote
  const first = finding.obligations.flatMap((o) => o.quotes)[0];
  const selected: Selected = chosen ?? (first ? { chunkId: first.chunk_id, quote: first.quote } : null);

  return (
    <>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-3">
            {finding.requirement.ref}
            <AiStatusLamp status={finding.ai_status} size="lg" />
          </span>
        }
        description={
          <Link href={`/runs/${finding.run_id}`} className="underline-offset-4 hover:text-magenta hover:underline">
            Back to the review
          </Link>
        }
      >
        <p className="content-text mt-4 max-w-[75ch] whitespace-pre-line text-[15px] leading-relaxed">{finding.requirement.text}</p>
      </PageHeader>

      <div className="grid gap-0 xl:grid-cols-[minmax(0,1fr)_minmax(0,0.9fr)]">
        <div className="min-w-0">
          <Section title="Obligations and evidence" description="What the requirement asks, and the verified quotes from the manuals. Select a citation to read its section.">
            <ol className="space-y-4">
              {finding.obligations.map((o, i) => (
                <ObligationBlock key={i} index={i} obligation={o} selected={selected} onSelect={setChosen} />
              ))}
            </ol>
          </Section>
          <Section title="The agent's rationale" className="pt-0">
            <p className="content-text max-w-[75ch] whitespace-pre-line leading-relaxed">{finding.rationale}</p>
            {finding.suggested_fix && (
              <div className="mt-4 max-w-[75ch] border-l-2 border-magenta pl-4">
                <p className="text-sm font-semibold">Suggested fix</p>
                <p className="content-text mt-1 whitespace-pre-line leading-relaxed">{finding.suggested_fix}</p>
              </div>
            )}
            <p className="mt-4 text-xs text-ink-soft">
              Assessed by {finding.model}, prompt {finding.prompt_version}, {formatTime(finding.created_at)}.
            </p>
          </Section>
          <ReviewPanel finding={finding} mutate={mutate} />
        </div>
        <aside className="min-w-0 border-t bg-card xl:sticky xl:top-0 xl:h-screen xl:overflow-y-auto xl:border-l xl:border-t-0">
          <SectionViewer selected={selected} follow={chosen !== null} />
        </aside>
      </div>
    </>
  );
}

function ObligationBlock({
  index,
  obligation,
  selected,
  onSelect,
}: {
  index: number;
  obligation: Obligation;
  selected: Selected;
  onSelect: (s: Selected) => void;
}) {
  const downgraded = obligation.proposed_label !== obligation.label;
  return (
    <li className="rounded-md border bg-card p-4">
      <div className="flex items-start justify-between gap-4">
        <p className="content-text font-medium leading-relaxed">
          <span className="mr-2 text-ink-soft">{index + 1}.</span>
          {obligation.text}
        </p>
        <Lamp tone={LABEL_TONE[obligation.label]} size="sm">{OBLIGATION_LABEL[obligation.label]}</Lamp>
      </div>
      {downgraded && (
        <p className="mt-2 text-sm text-ink-soft">
          The agent proposed &ldquo;{OBLIGATION_LABEL[obligation.proposed_label]}&rdquo;, but none of its quotes was found
          verbatim in the manual, so this counts as not found.
        </p>
      )}
      {obligation.quotes.length > 0 && (
        <ul className="mt-3 space-y-2">
          {obligation.quotes.map((q, i) => (
            <QuoteItem
              key={`${q.chunk_id}-${i}`}
              quote={q}
              active={selected?.chunkId === q.chunk_id && selected.quote === q.quote}
              onSelect={() => onSelect({ chunkId: q.chunk_id, quote: q.quote })}
            />
          ))}
        </ul>
      )}
      {obligation.dropped_quotes.length > 0 && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer text-ink-soft">
            {obligation.dropped_quotes.length} quote{obligation.dropped_quotes.length > 1 ? "s" : ""} dropped by verification
          </summary>
          <ul className="mt-2 space-y-2">
            {obligation.dropped_quotes.map((d, i) => (
              <li key={i} className="content-text border-l-2 border-input pl-3 text-ink-soft line-through decoration-ink-soft/40">
                {d.quote}
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}

function QuoteItem({ quote, active, onSelect }: { quote: Quote; active: boolean; onSelect: () => void }) {
  return (
    <li>
      <button
        type="button"
        onClick={onSelect}
        aria-pressed={active}
        className={cn(
          "w-full rounded-sm border-l-[3px] px-3 py-2 text-left transition-colors focus-visible:outline-2 focus-visible:outline-magenta",
          active ? "border-magenta bg-magenta/[0.06]" : "border-input hover:border-magenta/60 hover:bg-muted/60",
        )}
      >
        <span className="content-text block leading-relaxed">&ldquo;{quote.quote}&rdquo;</span>
        <span className="mt-1 block text-xs font-semibold text-magenta">
          {quote.citation}
          {quote.page != null && `, page ${quote.page}`}
        </span>
      </button>
    </li>
  );
}

/** follow: bring the quote into view once the reviewer picks a citation (not on first load). */
function SectionViewer({ selected, follow }: { selected: Selected; follow: boolean }) {
  const { data, error } = useSWR<ManualSection>(selected ? `/chunks/${selected.chunkId}/section` : null, fetcher);
  const markRef = useRef<HTMLElement>(null);

  useEffect(() => {
    if (follow) markRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [data, selected, follow]);

  if (!selected) {
    return <p className="px-6 py-8 text-sm text-ink-soft">This finding has no verified quote to show.</p>;
  }
  if (error) return <div className="px-6 py-8"><ErrorNote>{errorMessage(error)}</ErrorNote></div>;
  if (!data) return <p className="px-6 py-8 text-sm text-ink-soft">Opening the section…</p>;

  return (
    <div className="px-6 py-6">
      <p className="text-sm text-ink-soft">{data.title}</p>
      <h2 className="mt-0.5 text-lg font-semibold">
        {data.doc_type} {data.section_path}
      </h2>
      {data.context && <p className="content-text mt-1 text-sm text-ink-soft">{data.context}</p>}
      <div className="mt-5 space-y-3">
        {data.chunks.map((chunk) => {
          const isCited = chunk.chunk_id === selected.chunkId;
          return (
            <div
              key={chunk.chunk_id}
              className={cn("rounded-sm px-3 py-2", isCited && "bg-magenta/[0.05] ring-1 ring-magenta/25")}
            >
              <p className="mb-1 text-xs font-semibold text-ink-soft">
                {chunk.section_path}
                {chunk.page != null && `, page ${chunk.page}`}
              </p>
              <p className="content-text whitespace-pre-line text-[15px] leading-[1.75]">
                {isCited ? <Highlighted text={chunk.text} quote={selected.quote} markRef={markRef} /> : chunk.text}
              </p>
            </div>
          );
        })}
      </div>
      {data.truncated && <p className="mt-4 text-xs text-ink-soft">The section continues beyond what is shown.</p>}
    </div>
  );
}

/** Marks the quote in its chunk when it appears as written; verification normalizes whitespace and
 *  punctuation, so a verified quote may not match character for character. The chunk stays marked. */
function Highlighted({ text, quote, markRef }: { text: string; quote: string; markRef: React.RefObject<HTMLElement | null> }) {
  const at = text.indexOf(quote);
  if (at < 0) return <span ref={markRef as React.RefObject<HTMLSpanElement>}>{text}</span>;
  return (
    <>
      {text.slice(0, at)}
      <mark ref={markRef} className="rounded-[2px] bg-lamp-amber/35 px-0.5 text-inherit">
        {text.slice(at, at + quote.length)}
      </mark>
      {text.slice(at + quote.length)}
    </>
  );
}

// ---------------------------------------------------------------------------------------------
// Review: accept, change (another status, with a note) or reject (a note, no conclusion)

type Action = "accept" | "change" | "reject";

function ReviewPanel({ finding, mutate }: { finding: FindingDetail; mutate: KeyedMutator<FindingDetail> }) {
  const [action, setAction] = useState<Action | null>(null);
  const [status, setStatus] = useState<AiStatus | "">("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const needsNote = action === "change" || action === "reject";
  const ready = action && (!needsNote || note.trim()) && (action !== "change" || status);

  function choose(next: Action) {
    setAction(next);
    setError(null);
    setStatus("");
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!action) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await postJson<FindingDetail>(`/findings/${finding.id}/review`, {
        action,
        final_status: action === "change" ? status : undefined,
        note: note.trim() || undefined,
      });
      await mutate(updated, { revalidate: false });
      toast.success(action === "accept" ? "Accepted." : action === "change" ? "Status changed." : "Rejected.");
      setAction(null);
      setNote("");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section title="Your review" className="border-t bg-card">
      <div className="flex flex-wrap items-center gap-3">
        <FinalStatus finding={finding} />
        {finding.review_status !== "pending" && (
          <span className="text-sm text-ink-soft">{REVIEW_STATUS[finding.review_status]}</span>
        )}
      </div>
      {finding.note && (
        <p className="content-text mt-3 max-w-[75ch] whitespace-pre-line text-sm leading-relaxed">
          <span className="font-semibold">Note: </span>
          {finding.note}
        </p>
      )}

      <form onSubmit={submit} className="mt-5 max-w-2xl">
        <fieldset>
          <legend className="text-sm font-medium">{finding.review_status === "pending" ? "Decide" : "Review again"}</legend>
          <div className="mt-2 flex flex-wrap gap-2" role="group">
            <Button type="button" variant={action === "accept" ? "default" : "outline"} onClick={() => choose("accept")}>
              Accept {AI_STATUS[finding.ai_status].label.toLowerCase()}
            </Button>
            <Button type="button" variant={action === "change" ? "default" : "outline"} onClick={() => choose("change")}>
              Change status
            </Button>
            <Button type="button" variant={action === "reject" ? "default" : "outline"} onClick={() => choose("reject")}>
              Reject
            </Button>
          </div>
        </fieldset>

        {action === "change" && (
          <div className="mt-4 space-y-1.5">
            <Label htmlFor="final-status">New status</Label>
            <select
              id="final-status"
              value={status}
              onChange={(e) => setStatus(e.target.value as AiStatus)}
              required
              className="h-9 w-full max-w-xs rounded-md border border-input bg-card px-3 text-sm focus-visible:outline-2 focus-visible:outline-magenta"
            >
              <option value="">Choose a status…</option>
              {AI_STATUSES.filter((s) => s !== finding.ai_status).map((s) => (
                <option key={s} value={s}>{AI_STATUS[s].label}</option>
              ))}
            </select>
          </div>
        )}
        {action && (
          <div className="mt-4 space-y-1.5">
            <Label htmlFor="note">{needsNote ? "Note (required)" : "Note (optional)"}</Label>
            <Textarea
              id="note"
              dir="auto"
              rows={3}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder={action === "reject" ? "Why the finding cannot be used" : "What you checked or changed"}
            />
            {action === "reject" && (
              <p className="text-xs text-ink-soft">A rejected finding has no conclusion; it stays visible, and the export shows it as rejected.</p>
            )}
          </div>
        )}
        {error && <div className="mt-3"><ErrorNote>{error}</ErrorNote></div>}
        {action && (
          <Button type="submit" className="mt-4" disabled={busy || !ready}>
            {busy ? "Saving…" : action === "accept" ? "Save acceptance" : action === "change" ? "Save the new status" : "Save rejection"}
          </Button>
        )}
      </form>

      {finding.review_events.length > 0 && <ReviewLog events={finding.review_events} />}
    </Section>
  );
}

function describeState(state: ReviewEvent["after"]) {
  if (state.review_status === "pending") return "not reviewed";
  if (state.review_status === "rejected") return "rejected";
  return `${REVIEW_STATUS[state.review_status].toLowerCase()} as ${state.final_status ? AI_STATUS[state.final_status].label.toLowerCase() : "—"}`;
}

function ReviewLog({ events }: { events: ReviewEvent[] }) {
  return (
    <div className="mt-8 max-w-2xl">
      <h3 className="text-sm font-semibold">Review history</h3>
      <ol className="mt-2 divide-y border-y text-sm">
        {[...events].reverse().map((e, i) => (
          <li key={i} className="py-2.5">
            <p>
              <span className="font-medium">{e.actor}</span>: {describeState(e.before)} → {describeState(e.after)}
              <span className="text-ink-soft">, {formatTime(e.at)}</span>
            </p>
            {e.after.note && <p className="content-text mt-0.5 text-ink-soft">{e.after.note}</p>}
          </li>
        ))}
      </ol>
    </div>
  );
}
