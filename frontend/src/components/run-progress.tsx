import type { Counts } from "@/lib/types";

/** Done, failed and in-flight assessments as one segmented bar (included items only). */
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
      <span className="mt-1 block text-xs text-ink-soft">
        {finished} of {counts.included} assessed
        {counts.failed > 0 && <span className="text-lamp-red">, {counts.failed} failed</span>}
      </span>
    </span>
  );
}
