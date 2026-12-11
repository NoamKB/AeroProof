"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useMemo, useState } from "react";
import useSWR, { type KeyedMutator } from "swr";
import { toast } from "sonner";

import { EmptyState, ErrorNote, PageHeader, Section } from "@/components/app-shell";
import { AiStatusLamp, DarkLamp, FinalStatus, Lamp } from "@/components/lamp";
import { RunProgress } from "@/components/run-progress";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ApiError, errorMessage, fetcher, postJson } from "@/lib/api";
import type { Requirement, Run, RunItem } from "@/lib/types";
import { AI_STATUS, AI_STATUSES, JOB_STATUS, REVIEW_STATUS, RUN_STATUS, describeError, formatTime } from "@/lib/vocabulary";
import { cn } from "@/lib/utils";

const isActive = (run?: Run) => run?.status === "planning" || run?.status === "running";

export default function RunPage() {
  const { id } = useParams<{ id: string }>();
  const { data: run, error, mutate } = useSWR<Run>(`/runs/${id}`, fetcher, {
    refreshInterval: (r) => (isActive(r) ? 3000 : 0),
  });

  if (error) {
    return (
      <Section>
        <ErrorNote>{error instanceof ApiError && error.status === 404 ? "This review does not exist." : errorMessage(error)}</ErrorNote>
      </Section>
    );
  }
  if (!run) return <Section><p className="text-sm text-ink-soft">Loading the review…</p></Section>;

  const assessing = run.status === "running" || run.status === "completed";
  return (
    <>
      <PageHeader
        title={<span className="content-text block">{run.request_text}</span>}
        description={
          <>
            {RUN_STATUS[run.status]}, started {formatTime(run.created_at)}
          </>
        }
        actions={
          assessing && run.counts.done > 0 ? (
            <a href={`/api/runs/${run.id}/export`} download className={buttonVariants({ variant: "outline" })}>
              Export to Excel
            </a>
          ) : null
        }
      >
        {assessing && (
          <div className="mt-5 max-w-md">
            <RunProgress counts={run.counts} />
          </div>
        )}
      </PageHeader>

      {run.status === "planning" && <Planning />}
      {run.status === "plan_ready" && <ChecklistEditor run={run} mutate={mutate} />}
      {assessing && <Matrix run={run} mutate={mutate} />}
    </>
  );
}

function Planning() {
  return (
    <Section>
      <div className="flex max-w-3xl items-center gap-4 rounded-md border bg-card px-5 py-6">
        <span className="relative flex h-3 w-3" aria-hidden="true">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-magenta opacity-60" />
          <span className="relative inline-flex h-3 w-3 rounded-full bg-magenta" />
        </span>
        <div>
          <p className="font-medium">The planner is reading the requirement library.</p>
          <p className="text-sm text-ink-soft">The proposed checklist appears here in under a minute.</p>
        </div>
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------
// Checklist: the planner proposes, the reviewer decides (approve sends the final list once)

function ChecklistEditor({ run, mutate }: { run: Run; mutate: KeyedMutator<Run> }) {
  const { data: library } = useSWR<Requirement[]>("/requirements", fetcher);
  const [selected, setSelected] = useState<Set<number>>(
    () => new Set(run.items.filter((i) => i.included).map((i) => i.requirement_id)),
  );
  const [added, setAdded] = useState<Requirement[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const proposed = run.items.filter((i) => i.included);
  const suggested = run.items.filter((i) => !i.included);
  const inChecklist = new Set([...run.items.map((i) => i.requirement_id), ...added.map((r) => r.id)]);
  const others = (library ?? []).filter((r) => !inChecklist.has(r.id));

  const toggle = (requirementId: number, on: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(requirementId);
      else next.delete(requirementId);
      return next;
    });

  function addRequirement(idText: string) {
    const requirement = others.find((r) => r.id === Number(idText));
    if (!requirement) return;
    setAdded((prev) => [...prev, requirement]);
    toggle(requirement.id, true);
  }

  async function approve() {
    setBusy(true);
    setError(null);
    try {
      const updated = await postJson<Run>(`/runs/${run.id}/approve`, { requirement_ids: [...selected] });
      await mutate(updated, { revalidate: false });
      toast.success(`Assessment started for ${selected.size} requirements.`);
    } catch (e) {
      if (e instanceof ApiError && e.code === "service_unavailable") {
        toast.warning("Some assessments could not be queued. Retry them from the matrix.");
        await mutate();
      } else {
        setError(errorMessage(e));
      }
      setBusy(false);
    }
  }

  return (
    <>
      {run.error_code && run.items.length === 0 && (
        <Section className="pb-0">
          <div className="max-w-3xl rounded-md border border-lamp-amber/50 bg-lamp-amber/10 px-4 py-3 text-sm">
            The planner could not propose a checklist ({describeError(run.error_code)}). Pick the requirements yourself below.
          </div>
        </Section>
      )}
      <Section
        title="Proposed checklist"
        description="Requirements the planner considers necessary for this check. Untick any that do not apply."
      >
        {proposed.length === 0 ? (
          <p className="text-sm text-ink-soft">No proposal. Add requirements below.</p>
        ) : (
          <ChecklistGroup items={proposed} selected={selected} onToggle={toggle} />
        )}
      </Section>
      {suggested.length > 0 && (
        <Section
          title="Also worth considering"
          description="Related requirements the planner left out, with its reason. Tick one to include it."
          className="pt-0"
        >
          <ChecklistGroup items={suggested} selected={selected} onToggle={toggle} muted />
        </Section>
      )}
      <Section title="Add from the library" className="pt-0">
        {added.length > 0 && (
          <ul className="mb-4 max-w-4xl divide-y rounded-md border bg-card">
            {added.map((r) => (
              <ChecklistRow key={r.id} requirement={r} checked={selected.has(r.id)} onToggle={(on) => toggle(r.id, on)} reason="Added by you." />
            ))}
          </ul>
        )}
        <label className="sr-only" htmlFor="add-requirement">Add a requirement</label>
        <select
          id="add-requirement"
          value=""
          onChange={(e) => addRequirement(e.target.value)}
          disabled={others.length === 0}
          className="h-9 w-full max-w-xl rounded-md border border-input bg-card px-3 text-sm focus-visible:outline-2 focus-visible:outline-magenta"
        >
          <option value="">{others.length ? "Choose a requirement to add…" : "Every requirement is already listed"}</option>
          {others.map((r) => (
            <option key={r.id} value={r.id}>
              {r.ref}: {r.text.slice(0, 90)}
            </option>
          ))}
        </select>
      </Section>
      <div className="sticky bottom-0 border-t bg-card/95 px-6 py-4 backdrop-blur md:px-10">
        <div className="flex max-w-4xl flex-wrap items-center justify-between gap-3">
          <p className="text-sm">
            <span className="font-semibold">{selected.size}</span> requirements will be assessed against every ready manual.
          </p>
          <div className="flex items-center gap-3">
            {error && <span role="alert" className="text-sm text-lamp-red">{error}</span>}
            <Button onClick={approve} disabled={busy || selected.size === 0 || selected.size > 100}>
              {busy ? "Starting…" : `Approve and assess ${selected.size}`}
            </Button>
          </div>
        </div>
      </div>
    </>
  );
}

function ChecklistGroup({
  items,
  selected,
  onToggle,
  muted = false,
}: {
  items: RunItem[];
  selected: Set<number>;
  onToggle: (requirementId: number, on: boolean) => void;
  muted?: boolean;
}) {
  return (
    <ul className={cn("max-w-4xl divide-y rounded-md border bg-card", muted && "bg-card/60")}>
      {items.map((item) => (
        <ChecklistRow
          key={item.id}
          requirement={item.requirement}
          reason={item.planner_reason}
          checked={selected.has(item.requirement_id)}
          onToggle={(on) => onToggle(item.requirement_id, on)}
        />
      ))}
    </ul>
  );
}

function ChecklistRow({
  requirement,
  reason,
  checked,
  onToggle,
}: {
  requirement: Requirement;
  reason: string | null;
  checked: boolean;
  onToggle: (on: boolean) => void;
}) {
  const inputId = `req-${requirement.id}`;
  return (
    <li className="flex gap-4 px-4 py-3.5">
      <Checkbox id={inputId} checked={checked} onCheckedChange={(v) => onToggle(Boolean(v))} className="mt-1" />
      <label htmlFor={inputId} className="min-w-0 flex-1 cursor-pointer">
        <span className="flex flex-wrap items-baseline gap-x-3">
          <span className="font-semibold">{requirement.ref}</span>
          <span className="content-text text-sm text-ink-soft">{requirement.topic}</span>
        </span>
        <span className="content-text mt-1 line-clamp-3 block whitespace-pre-line text-sm leading-relaxed">{requirement.text}</span>
        {reason && <span className="content-text mt-2 block text-sm italic text-ink-soft">{reason}</span>}
      </label>
    </li>
  );
}

// ---------------------------------------------------------------------------------------------
// Matrix: one row per included requirement, the AI's proposal next to the reviewer's conclusion

function Matrix({ run, mutate }: { run: Run; mutate: KeyedMutator<Run> }) {
  const included = run.items.filter((i) => i.included);
  const excluded = run.items.length - included.length;
  const tally = useMemo(() => {
    const counts = Object.fromEntries(AI_STATUSES.map((s) => [s, 0])) as Record<string, number>;
    for (const item of included) if (item.finding) counts[item.finding.ai_status] += 1;
    return counts;
  }, [included]);
  const reviewed = included.filter((i) => i.finding && i.finding.review_status !== "pending").length;
  const withFinding = included.filter((i) => i.finding).length;

  async function retry(item: RunItem) {
    try {
      const updated = await postJson<Run>(`/runs/${run.id}/items/${item.id}/retry`, {});
      await mutate(updated, { revalidate: false });
      toast.success(`${item.requirement.ref} queued again.`);
    } catch (e) {
      toast.error(errorMessage(e));
      await mutate();
    }
  }

  return (
    <>
      <Section className="pb-0">
        <div className="flex flex-wrap items-center gap-2" aria-label="AI assessment by status">
          {AI_STATUSES.map((s) => (
            <Lamp key={s} tone={AI_STATUS[s].tone} className={tally[s] === 0 ? "opacity-35" : undefined}>
              <span className="tabular-nums">{tally[s]}</span>&nbsp;&nbsp;{AI_STATUS[s].label}
            </Lamp>
          ))}
          <span className="ml-2 text-sm text-ink-soft">
            {reviewed} of {withFinding} findings reviewed
          </span>
        </div>
      </Section>
      <Section>
        {included.length === 0 ? (
          <EmptyState title="Nothing to assess" />
        ) : (
          <div className="overflow-x-auto rounded-md border bg-card">
            <table className="w-full min-w-[56rem] text-sm">
              <thead className="border-b text-left text-ink-soft">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Requirement</th>
                  <th className="w-52 px-4 py-2.5 font-medium">AI assessment</th>
                  <th className="w-52 px-4 py-2.5 font-medium">Reviewer</th>
                  <th className="w-44 px-4 py-2.5 font-medium">Evidence</th>
                </tr>
              </thead>
              <tbody>
                {included.map((item) => (
                  <MatrixRow key={item.id} item={item} onRetry={() => retry(item)} />
                ))}
              </tbody>
            </table>
          </div>
        )}
        {excluded > 0 && (
          <p className="mt-3 text-sm text-ink-soft">{excluded === 1 ? "1 proposed requirement was" : `${excluded} proposed requirements were`} left out of this review.</p>
        )}
      </Section>
    </>
  );
}

function MatrixRow({ item, onRetry }: { item: RunItem; onRetry: () => void }) {
  const finding = item.finding;
  const canRetry = item.job_status === "failed" || (item.job_status === "pending" && item.error_code);
  return (
    <tr className="border-b align-top last:border-0">
      <td className="px-4 py-3.5">
        {finding ? (
          <Link
            href={`/findings/${finding.id}`}
            className="group block rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-magenta"
          >
            <span className="font-semibold group-hover:text-magenta group-hover:underline group-hover:underline-offset-4">
              {item.requirement.ref}
            </span>
            <span className="content-text mt-0.5 line-clamp-2 block text-ink-soft">{item.requirement.text}</span>
          </Link>
        ) : (
          <>
            <span className="font-semibold">{item.requirement.ref}</span>
            <span className="content-text mt-0.5 line-clamp-2 block text-ink-soft">{item.requirement.text}</span>
          </>
        )}
      </td>
      <td className="px-4 py-3.5">
        {finding ? (
          <AiStatusLamp status={finding.ai_status} size="sm" />
        ) : (
          <span className="flex flex-col items-start gap-1.5">
            {item.job_status === "failed" ? (
              <span className="text-sm font-semibold text-lamp-red">{JOB_STATUS.failed}</span>
            ) : (
              <DarkLamp size="sm">{JOB_STATUS[item.job_status]}{item.job_status === "queued" ? "…" : ""}</DarkLamp>
            )}
            {item.error_code && <span className="max-w-48 text-xs text-ink-soft">{describeError(item.error_code)}</span>}
            {canRetry && (
              <Button size="sm" variant="outline" onClick={onRetry}>
                Retry
              </Button>
            )}
          </span>
        )}
      </td>
      <td className="px-4 py-3.5">
        {finding ? (
          <span className="flex flex-col items-start gap-1">
            <FinalStatus finding={finding} size="sm" />
            {finding.review_status !== "pending" && (
              <span className="text-xs text-ink-soft">{REVIEW_STATUS[finding.review_status]}</span>
            )}
          </span>
        ) : (
          <span className="text-ink-soft">—</span>
        )}
      </td>
      <td className="px-4 py-3.5">
        {finding && finding.references.length > 0 ? (
          <ul className="space-y-0.5">
            {finding.references.map((ref) => (
              <li key={ref} className="whitespace-nowrap font-medium">{ref}</li>
            ))}
          </ul>
        ) : (
          <span className="text-ink-soft">{finding ? "No verified quote" : "—"}</span>
        )}
      </td>
    </tr>
  );
}
