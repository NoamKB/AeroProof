"use client";

import { useState } from "react";

import { Wordmark } from "@/components/app-shell";
import { Lamp } from "@/components/lamp";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, api, errorMessage } from "@/lib/api";

export default function LoginPage() {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api("/auth/login", {
        method: "POST",
        body: JSON.stringify({ username: form.get("username"), password: form.get("password") }),
      });
      // A full page load on purpose: it drops cached data and lets the proxy see the new cookie.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/runs");
    } catch (e) {
      setError(
        e instanceof ApiError && e.code === "invalid_credentials"
          ? "The username or password is not correct."
          : errorMessage(e),
      );
      setBusy(false);
    }
  }

  return (
    <div className="grid min-h-screen md:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
      <section className="flex flex-col justify-between bg-sidebar px-8 py-10 text-sidebar-foreground md:px-14">
        <Wordmark />
        <div className="my-14 max-w-md">
          <p className="text-[28px] font-semibold leading-snug text-white">
            Check operator manuals against the regulations, with the evidence on the page.
          </p>
          <p className="mt-4 text-[15px] leading-relaxed text-sidebar-foreground/75">
            An agent reads the manuals and quotes them. Every quote is verified against the manual, and
            the status follows from the evidence. You decide what stands.
          </p>
          <div className="mt-10 grid max-w-sm grid-cols-2 gap-2" aria-label="Assessment statuses">
            <Lamp tone="green">Covered</Lamp>
            <Lamp tone="amber">Partial</Lamp>
            <Lamp tone="red">Possibly non-compliant</Lamp>
            <Lamp tone="slate">No evidence found</Lamp>
          </div>
        </div>
        <p className="text-xs text-sidebar-foreground/50">Decision support, not a compliance authority.</p>
      </section>

      <section className="flex items-center justify-center bg-background px-6 py-12">
        <form onSubmit={onSubmit} className="w-full max-w-sm" aria-describedby={error ? "login-error" : undefined}>
          <h1 className="text-2xl font-semibold">Sign in</h1>
          <p className="mt-1 text-sm text-ink-soft">Use the reviewer account.</p>
          <div className="mt-8 space-y-5">
            <div className="space-y-1.5">
              <Label htmlFor="username">Username</Label>
              <Input id="username" name="username" autoComplete="username" required autoFocus />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="password">Password</Label>
              <Input id="password" name="password" type="password" autoComplete="current-password" required />
            </div>
            {error && (
              <p id="login-error" role="alert" className="text-sm text-lamp-red">
                {error}
              </p>
            )}
            <Button type="submit" className="h-10 w-full" disabled={busy}>
              {busy ? "Signing in…" : "Sign in"}
            </Button>
          </div>
        </form>
      </section>
    </div>
  );
}
