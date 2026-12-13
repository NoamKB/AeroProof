"use client";

import { useRef, useState } from "react";
import useSWR from "swr";
import { toast } from "sonner";
import { Loader2Icon } from "lucide-react";

import { EmptyState, ErrorNote, PageHeader, Section } from "@/components/app-shell";
import { IngestionSteps } from "@/components/ingestion-steps";
import { Lamp } from "@/components/lamp";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, api, errorMessage, fetcher } from "@/lib/api";
import type { ManualDocument } from "@/lib/types";
import { DOCUMENT_STATUS, describeError, formatTime } from "@/lib/vocabulary";

const MANUAL_TYPES = ["OM-A", "OM-B", "OM-C", "OM-D", "SMS", "MCM", "ERP", "QM"];

export default function DocumentsPage() {
  const { data, error, mutate } = useSWR<ManualDocument[]>("/documents", fetcher, {
    // Keep watching while a manual is still being indexed
    refreshInterval: (docs) =>
      docs?.some((d) => d.status === "queued" || d.status === "processing") ? 3000 : 0,
  });

  return (
    <>
      <PageHeader
        title="Manuals"
        description="The operator's manuals the agent searches. A manual is used once it is ready."
      />
      <Section title="Add a manual" description="Word (.docx, with a numbered heading outline) or PDF, up to 20 MB.">
        <UploadForm onUploaded={() => mutate()} />
      </Section>
      <Section title="Loaded manuals" className="pt-2">
        {error && <ErrorNote>{errorMessage(error)}</ErrorNote>}
        {data && data.length === 0 && (
          <EmptyState title="No manuals yet">Add the first manual above; assessments search every ready manual.</EmptyState>
        )}
        {data && data.length > 0 && (
          <div className="overflow-x-auto rounded-md border bg-card">
            <table className="w-full text-sm">
              <thead className="border-b text-left text-ink-soft">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Manual</th>
                  <th className="px-4 py-2.5 font-medium">Title</th>
                  <th className="px-4 py-2.5 font-medium">Status</th>
                  <th className="px-4 py-2.5 font-medium">Added</th>
                </tr>
              </thead>
              <tbody>
                {data.map((doc) => (
                  <tr key={doc.id} className="border-b last:border-0">
                    <td className="px-4 py-3 font-semibold">{doc.doc_type ?? "—"}</td>
                    <td className="content-text px-4 py-3">{doc.title}</td>
                    <td className="px-4 py-3">
                      <DocumentStatusCell doc={doc} />
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-ink-soft">{formatTime(doc.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>
    </>
  );
}

function DocumentStatusCell({ doc }: { doc: ManualDocument }) {
  if (doc.status === "ready") return <Lamp tone="green" size="sm">{DOCUMENT_STATUS.ready}</Lamp>;
  if (doc.status === "failed") {
    return (
      <span className="flex flex-wrap items-center gap-2">
        <Lamp tone="red" size="sm">{DOCUMENT_STATUS.failed}</Lamp>
        <span className="text-xs text-ink-soft">{describeError(doc.error_code)} Upload the file again to retry.</span>
      </span>
    );
  }
  return <IngestionSteps current={doc.status} />;
}

function UploadForm({ onUploaded }: { onUploaded: () => void }) {
  const formRef = useRef<HTMLFormElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    if (!(form.get("title") as string)?.trim()) form.delete("title");
    setBusy(true);
    setError(null);
    try {
      const doc = await api<ManualDocument>("/documents", { method: "POST", body: form });
      toast.success(`${doc.doc_type} uploaded and queued for indexing.`);
      formRef.current?.reset();
      onUploaded();
    } catch (e) {
      setError(
        e instanceof ApiError && e.code === "duplicate_document"
          ? "This file is already loaded."
          : errorMessage(e),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <form ref={formRef} onSubmit={onSubmit} className="grid max-w-4xl gap-4 md:grid-cols-[10rem_1fr_1fr_auto] md:items-end">
      <div className="space-y-1.5">
        <Label htmlFor="doc_type">Manual</Label>
        <Input id="doc_type" name="doc_type" list="manual-types" placeholder="OM-A" required />
      </div>
      <datalist id="manual-types">
        {MANUAL_TYPES.map((t) => (
          <option key={t} value={t} />
        ))}
      </datalist>
      <div className="space-y-1.5">
        <Label htmlFor="title">Title (optional)</Label>
        <Input id="title" name="title" placeholder="The file name if left empty" />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="file">File</Label>
        <Input id="file" name="file" type="file" accept=".pdf,.docx" required className="file:mr-3 file:font-medium" />
      </div>
      <Button type="submit" disabled={busy} className="h-9">
        {busy && <Loader2Icon className="animate-spin" aria-hidden="true" />}
        {busy ? "Uploading…" : "Add manual"}
      </Button>
      {busy && (
        <div className="md:col-span-4">
          <IngestionSteps current="uploading" />
        </div>
      )}
      {error && (
        <div className="md:col-span-4">
          <ErrorNote>{error}</ErrorNote>
        </div>
      )}
    </form>
  );
}
