"use client";

import { useMemo, useRef, useState } from "react";
import useSWR from "swr";
import { toast } from "sonner";

import { EmptyState, ErrorNote, PageHeader, Section } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorMessage, fetcher } from "@/lib/api";
import type { Requirement } from "@/lib/types";

export default function RequirementsPage() {
  const { data, error, mutate } = useSWR<Requirement[]>("/requirements", fetcher);
  const [query, setQuery] = useState("");

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!data || !q) return data;
    return data.filter((r) => `${r.ref} ${r.topic} ${r.text}`.toLowerCase().includes(q));
  }, [data, query]);

  return (
    <>
      <PageHeader
        title="Requirements"
        description="The regulatory library every review is checked against. Imported once; a reference already in the library is never overwritten."
      />
      <Section title="Import" description="CSV or Excel with the columns ref, topic and text. Rows are checked first: if any row is invalid, nothing is imported.">
        <ImportForm onImported={() => mutate()} />
      </Section>
      <Section className="pt-2">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <h2 className="text-base font-semibold">
            Library {data && <span className="font-normal text-ink-soft">({data.length})</span>}
          </h2>
          <div className="w-full max-w-xs">
            <Label htmlFor="filter" className="sr-only">Filter requirements</Label>
            <Input
              id="filter"
              type="search"
              placeholder="Filter by reference or text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
        </div>
        {error && <ErrorNote>{errorMessage(error)}</ErrorNote>}
        {data && data.length === 0 && <EmptyState title="The library is empty">Import a requirements file above.</EmptyState>}
        {shown && shown.length > 0 && (
          <div className="overflow-x-auto rounded-md border bg-card">
            <table className="w-full text-sm">
              <thead className="border-b text-left text-ink-soft">
                <tr>
                  <th className="w-32 px-4 py-2.5 font-medium">Reference</th>
                  <th className="w-48 px-4 py-2.5 font-medium">Topic</th>
                  <th className="px-4 py-2.5 font-medium">Requirement</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => (
                  <tr key={r.id} className="border-b align-top last:border-0">
                    <td className="whitespace-nowrap px-4 py-3 font-semibold">{r.ref}</td>
                    <td className="content-text px-4 py-3 text-ink-soft">{r.topic}</td>
                    <td className="content-text max-w-[70ch] whitespace-pre-line px-4 py-3 leading-relaxed">{r.text}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {shown && data && data.length > 0 && shown.length === 0 && (
          <EmptyState title="No requirement matches the filter" />
        )}
      </Section>
    </>
  );
}

function ImportForm({ onImported }: { onImported: () => void }) {
  const formRef = useRef<HTMLFormElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await api<{ total: number; created: number; skipped: number }>("/requirements/import", {
        method: "POST",
        body: new FormData(event.currentTarget),
      });
      toast.success(`Imported ${result.created} of ${result.total} rows (${result.skipped} already in the library).`);
      formRef.current?.reset();
      onImported();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form ref={formRef} onSubmit={onSubmit} className="flex max-w-xl flex-wrap items-end gap-3">
      <div className="min-w-64 flex-1 space-y-1.5">
        <Label htmlFor="req-file">File</Label>
        <Input id="req-file" name="file" type="file" accept=".csv,.xlsx" required className="file:mr-3 file:font-medium" />
      </div>
      <Button type="submit" disabled={busy}>
        {busy ? "Importing…" : "Import requirements"}
      </Button>
      {error && (
        <div className="w-full">
          <ErrorNote>{error}</ErrorNote>
        </div>
      )}
    </form>
  );
}
