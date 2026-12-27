"use client";

import { useEffect, useState } from "react";
import { ArrowUpRight, Download, Loader2, Trash2 } from "lucide-react";
import { apiFetch } from "@/lib/api";
import {
  ExtractFormResponseSchema,
  FormListResponseSchema,
  type CanonicalForm,
  type FormSummary,
} from "@/lib/schemas";

interface HistoryViewProps {
  onOpenForm: (schema: CanonicalForm) => void;
}

const SOURCE_LABELS: Record<string, string> = {
  acroform: "Interactive PDF",
  scanned_pdf: "Scanned PDF",
  image: "Image Form",
};

function formatDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

export function HistoryView({ onOpenForm }: HistoryViewProps) {
  const [forms, setForms] = useState<FormSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  async function loadForms() {
    setLoading(true);
    setStatusMsg(null);
    try {
      const res = await apiFetch("/api/forms", { cache: "no-store" });
      if (!res.ok) return;
      const parsed = FormListResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setForms(parsed.data.forms);
      }
    } catch {
      setStatusMsg("Could not reach backend API.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadForms();
  }, []);

  async function handleOpen(formId: string) {
    setBusyId(formId);
    setStatusMsg(null);
    try {
      const res = await apiFetch(`/api/forms/${formId}`, { cache: "no-store" });
      if (!res.ok) throw new Error("Could not load form.");
      const parsed = ExtractFormResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        onOpenForm(parsed.data.schema_data);
      }
    } catch {
      setStatusMsg("Could not open form.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleDownload(item: FormSummary) {
    setBusyId(item.form_id);
    setStatusMsg(null);
    try {
      const res = await apiFetch(`/api/forms/${item.form_id}/download`, {
        method: "GET",
      });
      if (!res.ok) throw new Error("Download failed.");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `filled_${item.original_filename}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch {
      setStatusMsg("Could not download filled form.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(formId: string) {
    setBusyId(formId);
    setStatusMsg(null);
    try {
      const res = await apiFetch(`/api/forms/${formId}`, { method: "DELETE" });
      if (res.ok) {
        setForms((prev) => prev.filter((item) => item.form_id !== formId));
      } else {
        setStatusMsg("Could not delete form.");
      }
    } catch {
      setStatusMsg("Could not delete form.");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section className="mx-auto max-w-3xl">
      <div className="flex flex-wrap items-baseline justify-between gap-4 border-b border-white/[0.06] pb-5">
        <div>
          <h1 className="text-[20px] font-medium tracking-tight text-[#F4F4F5]">
            History
          </h1>
          <p className="mt-1 text-[13px] text-[#8E9299]">
            Re-open or re-download your previously uploaded and filled forms.
          </p>
        </div>

        <span className="text-[12px] tabular-nums text-[#5E626A]">
          {forms.length} {forms.length === 1 ? "form" : "forms"}
        </span>
      </div>

      {statusMsg && (
        <p className="mt-4 text-[12px] text-amber-200/85">{statusMsg}</p>
      )}

      {loading ? (
        <div className="flex items-center justify-center py-16 text-[13px] text-[#5E626A]">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          Loading...
        </div>
      ) : forms.length === 0 ? (
        <div className="py-16 text-center">
          <p className="text-[14px] text-[#8E9299]">No forms saved yet.</p>
          <p className="mt-1 text-[12px] text-[#5E626A]">
            Upload a PDF or image form to see it here.
          </p>
        </div>
      ) : (
        <div className="mt-2">
          {forms.map((item) => {
            const isApproved = item.status === "approved";
            const isBusy = busyId === item.form_id;
            return (
              <div
                key={item.form_id}
                className="group flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.06] py-4 -mx-3 px-3 rounded-lg transition-colors hover:bg-white/[0.02]"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className="truncate text-[14px] font-medium text-[#F4F4F5]">
                      {item.title}
                    </span>
                    <span className="inline-flex shrink-0 items-center gap-1.5 text-[11px] text-[#8E9299]">
                      <span
                        className={`h-[5px] w-[5px] rounded-full ${
                          isApproved ? "bg-emerald-300/90" : "bg-amber-200/80"
                        }`}
                      />
                      {isApproved ? "Approved" : "In review"}
                    </span>
                  </div>
                  <p className="mt-1 truncate text-[12px] text-[#5E626A]">
                    {item.original_filename} · {SOURCE_LABELS[item.source_type] ?? item.source_type} ·{" "}
                    <span className="tabular-nums">
                      {item.filled_count}/{item.total_count} filled
                    </span>{" "}
                    · {formatDate(item.created_at)}
                  </p>
                </div>

                <div className="flex shrink-0 items-center gap-1.5">
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleOpen(item.form_id)}
                    className="inline-flex items-center gap-1 rounded-full border border-white/[0.08] bg-white/[0.03] px-3 py-1.5 text-[11.5px] text-[#F4F4F5] transition-colors hover:bg-white/[0.09] disabled:opacity-40"
                    title="Open in workspace"
                  >
                    <ArrowUpRight className="h-3.5 w-3.5 stroke-[1.6]" />
                    <span>Open</span>
                  </button>

                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleDownload(item)}
                    className="inline-flex items-center justify-center rounded-full border border-white/[0.08] bg-white/[0.03] p-1.5 text-[#8E9299] transition-colors hover:bg-white/[0.09] hover:text-[#F4F4F5] disabled:opacity-40"
                    title="Download filled form"
                    aria-label={`Download ${item.title}`}
                  >
                    {isBusy ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Download className="h-3.5 w-3.5 stroke-[1.6]" />
                    )}
                  </button>

                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleDelete(item.form_id)}
                    className="inline-flex items-center justify-center rounded-full p-1.5 text-[#5E626A] transition-colors hover:bg-white/[0.05] hover:text-rose-300 disabled:opacity-40"
                    title="Delete form from History"
                    aria-label={`Delete ${item.title}`}
                  >
                    <Trash2 className="h-3.5 w-3.5 stroke-[1.6]" />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
