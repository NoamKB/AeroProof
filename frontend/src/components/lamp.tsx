import { cn } from "@/lib/utils";
import { AI_STATUS, type Tone } from "@/lib/vocabulary";
import type { AiStatus, FindingSummary, ReviewStatus } from "@/lib/types";

// Status as a flight-deck annunciator: a lit, square-cornered cell in the deck's warning colours.
// The one loud element of the interface; everything around it stays quiet.

const LIT: Record<Tone, string> = {
  green: "bg-lamp-green text-white border-[#145a37]",
  amber: "bg-lamp-amber text-[#2a1c00] border-[#b07c0f]",
  red: "bg-lamp-red text-white border-[#8e211d]",
  slate: "bg-lamp-slate text-white border-[#434d5a]",
  magenta: "bg-magenta text-white border-[#76103f]",
  dark: "bg-[#2a3445] text-[#c9d2de] border-[#1a2230]",
};

export function Lamp({
  tone,
  children,
  size = "md",
  className,
}: {
  tone: Tone;
  children: React.ReactNode;
  size?: "sm" | "md" | "lg";
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center justify-center whitespace-nowrap rounded-[2px] border font-semibold",
        "shadow-[inset_0_1px_0_rgba(255,255,255,0.25),inset_0_-1px_0_rgba(0,0,0,0.15)]",
        size === "sm" && "h-6 px-2 text-xs",
        size === "md" && "h-7 px-2.5 text-[13px]",
        size === "lg" && "h-9 px-3.5 text-sm",
        LIT[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

/** An unlit lamp: nothing to show yet (pending, failed, excluded). */
export function DarkLamp({ children, size = "md" }: { children: React.ReactNode; size?: "sm" | "md" }) {
  return (
    <span
      className={cn(
        "inline-flex items-center justify-center whitespace-nowrap rounded-[2px] border border-dashed border-input text-ink-soft",
        size === "sm" ? "h-6 px-2 text-xs" : "h-7 px-2.5 text-[13px]",
      )}
    >
      {children}
    </span>
  );
}

export function AiStatusLamp({ status, size }: { status: AiStatus; size?: "sm" | "md" | "lg" }) {
  const { label, tone } = AI_STATUS[status];
  return (
    <Lamp tone={tone} size={size}>
      {label}
    </Lamp>
  );
}

/** The reviewer's conclusion, by the export's rule: only accepted or changed findings have one. */
export function FinalStatus({
  finding,
  size,
}: {
  finding: Pick<FindingSummary, "review_status" | "final_status"> | null;
  size?: "sm" | "md";
}) {
  if (!finding || finding.review_status === "pending") return <DarkLamp size={size}>Awaiting review</DarkLamp>;
  if (finding.review_status === "rejected" || !finding.final_status) {
    return <DarkLamp size={size}>Rejected: no conclusion</DarkLamp>;
  }
  return <AiStatusLamp status={finding.final_status} size={size} />;
}

export function reviewTone(status: ReviewStatus): string {
  return status === "pending" ? "text-ink-soft" : "text-foreground font-medium";
}
