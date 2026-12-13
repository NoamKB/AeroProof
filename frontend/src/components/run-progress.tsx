import type { Counts } from "@/lib/types";

/** Done, failed and in-flight assessments as one segmented bar (included items only).
 *  The pulsing dot means requirements are sent for assessment and not finished (counts.queued):
 *  queued or being worked on, the API does not tell which. */
export function RunProgress({ counts, compact = false }: { counts: Counts; compact?: boolean }) {
  const total = Math.max(counts.included, 1);
  const pct = (n: number) => `${(n / total) * 100}%`;
  const finished = counts.done + counts.failed;
  return (
    <span className={compact ? "mt-1.5 block" : "block"}>
      <span
        className="flex h-1.5 overflow-hidden rounded-full bg-muted"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={counts.included}
        aria-valuenow={finished}
        aria-label="Assessments finished"
      >
        <span className="bg-primary transition-[width] duration-500" style={{ width: pct(counts.done) }} />
        <span className="bg-lamp-red transition-[width] duration-500" style={{ width: pct(counts.failed) }} />
      </span>
      <span className="mt-1 flex items-center gap-1.5 text-xs text-ink-soft">
        {counts.queued > 0 && (
          <span aria-hidden="true" className="relative flex h-2 w-2">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-magenta opacity-60" />
            <span className="relative inline-flex h-2 w-2 rounded-full bg-magenta" />
          </span>
        )}
        <span>
          {finished} of {counts.included} assessed
          {counts.failed > 0 && <span className="text-lamp-red">, {counts.failed} failed</span>}
          {counts.queued > 0 && <span className="sr-only">, {counts.queued} sent for assessment and not finished</span>}
        </span>
      </span>
    </span>
  );
}
