"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { cn } from "@/lib/utils";

const NAV = [
  { href: "/runs", label: "Reviews" },
  { href: "/documents", label: "Manuals" },
  { href: "/requirements", label: "Requirements" },
];

async function signOut() {
  await fetch("/api/auth/logout", { method: "POST" });
  // A full page load on purpose: it drops cached data and lets the proxy see the new cookie.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign("/login");
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <aside className="flex shrink-0 flex-col bg-sidebar text-sidebar-foreground md:sticky md:top-0 md:h-screen md:w-56">
        <div className="flex items-center justify-between px-5 py-5 md:block">
          <Link href="/runs" className="block rounded-sm focus-visible:outline-2 focus-visible:outline-magenta">
            <Wordmark />
          </Link>
          <button
            type="button"
            onClick={signOut}
            className="text-sm text-sidebar-foreground/70 hover:text-white focus-visible:outline-2 focus-visible:outline-magenta md:hidden"
          >
            Sign out
          </button>
        </div>
        <nav aria-label="Main" className="flex gap-1 overflow-x-auto px-3 pb-3 md:flex-col md:pb-0">
          {NAV.map((item) => {
            const active = pathname === item.href || pathname.startsWith(`${item.href}/`)
              || (item.href === "/runs" && pathname.startsWith("/findings/"));
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "relative rounded-sm px-3 py-2 text-sm transition-colors focus-visible:outline-2 focus-visible:outline-magenta",
                  active
                    ? "bg-sidebar-accent text-white before:absolute before:inset-y-1.5 before:left-0 before:w-[3px] before:rounded-full before:bg-magenta"
                    : "text-sidebar-foreground/80 hover:bg-sidebar-accent/60 hover:text-white",
                )}
              >
                {item.label}
              </Link>
            );
          })}
        </nav>
        <div className="mt-auto hidden px-5 py-5 md:block">
          <button
            type="button"
            onClick={signOut}
            className="text-sm text-sidebar-foreground/70 underline-offset-4 hover:text-white hover:underline focus-visible:outline-2 focus-visible:outline-magenta"
          >
            Sign out
          </button>
          <p className="mt-4 text-xs leading-relaxed text-sidebar-foreground/50">
            Decision support. Every conclusion is the reviewer&apos;s.
          </p>
        </div>
      </aside>
      <main className="min-w-0 flex-1">{children}</main>
    </div>
  );
}

export function Wordmark({ inverted = true }: { inverted?: boolean }) {
  return (
    <span className={cn("flex items-center gap-2 text-lg font-semibold", inverted ? "text-white" : "text-foreground")}>
      <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">
        {/* a runway threshold seen from the approach: the product's mark */}
        <path d="M8 20 L10 2 H12 L14 20 Z" fill="currentColor" opacity="0.9" />
        <path d="M3 20 L7 9" stroke="var(--magenta)" strokeWidth="2" strokeLinecap="round" />
        <path d="M19 20 L15 9" stroke="var(--magenta)" strokeWidth="2" strokeLinecap="round" />
      </svg>
      AeroProof
    </span>
  );
}

export function PageHeader({
  title,
  description,
  actions,
  children,
}: {
  title: React.ReactNode;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <header className="border-b bg-card px-6 py-6 md:px-10">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 max-w-3xl">
          <h1 className="text-2xl font-semibold leading-tight tracking-[-0.01em]">{title}</h1>
          {description && <div className="mt-1.5 text-[15px] leading-relaxed text-ink-soft">{description}</div>}
        </div>
        {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {children}
    </header>
  );
}

export function Section({
  title,
  description,
  children,
  className,
}: {
  title?: string;
  description?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section className={cn("px-6 py-6 md:px-10", className)}>
      {title && <h2 className="text-base font-semibold">{title}</h2>}
      {description && <p className="mt-1 max-w-3xl text-sm text-ink-soft">{description}</p>}
      <div className={title || description ? "mt-4" : undefined}>{children}</div>
    </section>
  );
}

export function EmptyState({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="rounded-md border border-dashed bg-card px-6 py-10 text-center">
      <p className="font-medium">{title}</p>
      {children && <div className="mx-auto mt-1.5 max-w-md text-sm text-ink-soft">{children}</div>}
    </div>
  );
}

export function ErrorNote({ children }: { children: React.ReactNode }) {
  return (
    <p role="alert" className="rounded-sm border border-lamp-red/30 bg-lamp-red/5 px-3 py-2 text-sm text-lamp-red">
      {children}
    </p>
  );
}
