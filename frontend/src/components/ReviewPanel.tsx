"use client";

import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import {
  BookmarkPlus,
  Check,
  Download,
  HelpCircle,
  Loader2,
  PenTool,
} from "lucide-react";
import type { CanonicalForm, FieldSource, FormField } from "@/lib/schemas";

interface ReviewPanelProps {
  form: CanonicalForm | null;
  hoveredFieldId: string | null;
  focusedFieldId: string | null;
  onHoverField: (fieldId: string | null) => void;
  onFocusField: (fieldId: string | null) => void;
  onUpdateField: (fieldId: string, value: string | boolean | null) => void;
  onApprove: () => void;
  isApproving: boolean;
  errorMessage: string | null;
}

const SOURCE_BADGE: Record<FieldSource, { label: string; className: string }> = {
  vault: {
    label: "Vault",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/25",
  },
  voice: {
    label: "Voice",
    className: "bg-violet-500/15 text-violet-300 border-violet-500/25",
  },
  manual: {
    label: "Manual",
    className: "bg-sky-500/15 text-sky-300 border-sky-500/25",
  },
  missing: {
    label: "Missing",
    className: "bg-amber-500/15 text-amber-300 border-amber-500/25",
  },
};

function isFieldFilled(field: FormField): boolean {
  if (field.type === "checkbox") {
    return field.value === true;
  }
  return field.value !== null && String(field.value).trim() !== "";
}

export function ReviewPanel({
  form,
  hoveredFieldId,
  focusedFieldId,
  onHoverField,
  onFocusField,
  onUpdateField,
  onApprove,
  isApproving,
  errorMessage,
}: ReviewPanelProps) {
  const inputRefs = useRef<Record<string, HTMLInputElement | null>>({});
  const rowRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const [saveToVaultMap, setSaveToVaultMap] = useState<Record<string, boolean>>({});
  const [hintFieldId, setHintFieldId] = useState<string | null>(null);

  useEffect(() => {
    if (!focusedFieldId) return;
    const row = rowRefs.current[focusedFieldId];
    if (row) {
      row.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
    const input = inputRefs.current[focusedFieldId];
    if (input) {
      input.focus();
    }
  }, [focusedFieldId]);

  if (!form) {
    return (
      <aside className="flex flex-col gap-4 rounded-2xl border border-white/[0.08] bg-[#1C1D20] p-6">
        <div>
          <h2 className="text-[15px] font-semibold text-[#F5F5F7]">
            HITL Review &amp; Triage
          </h2>
          <p className="mt-1 text-[12px] leading-relaxed text-[#8E9299]">
            Upload a PDF or image form on the left to inspect extracted fields, edit values,
            and preview exact bounding-box alignment before downloading.
          </p>
        </div>

        <div className="rounded-xl border border-white/[0.06] bg-[#131416] p-4 text-[12px] text-[#8E9299]">
          <p className="font-medium text-[#F5F5F7]">Try the sample AcroForm PDF</p>
          <p className="mt-1">
            Upload{" "}
            <code className="rounded bg-[#1C1D20] px-1.5 py-0.5 font-mono text-[11px] text-[#F5F5F7]">
              backend/tmp/sample_hostel_leave.pdf
            </code>{" "}
            to test real PDF extraction and download.
          </p>
        </div>

        <button
          type="button"
          disabled
          className="mt-auto w-full rounded-full bg-[#FFFFFF] px-4 py-2.5 text-[13px] font-semibold text-[#111214] opacity-35 cursor-not-allowed"
        >
          Approve &amp; Download Filled Form
        </button>
      </aside>
    );
  }

  const total = form.fields.length;
  const filledCount = form.fields.filter(isFieldFilled).length;
  const needsReviewCount = form.fields.filter(
    (f) => isFieldFilled(f) && f.confidence < 0.75
  ).length;
  const missingCount = total - filledCount;

  const filledPct = total > 0 ? (filledCount / total) * 100 : 0;
  const reviewPct = total > 0 ? (needsReviewCount / total) * 100 : 0;

  return (
    <aside className="flex max-h-[82vh] flex-col rounded-2xl border border-white/[0.08] bg-[#1C1D20] p-5">
      {/* Triage Progress Header */}
      <div className="pb-4 border-b border-white/[0.08]">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-[15px] font-semibold text-[#F5F5F7]">
            HITL Review &amp; Triage
          </h2>
          <span className="text-[12px] font-medium text-[#F5F5F7]">
            {filledCount}/{total} filled
          </span>
        </div>

        <p className="mt-1 text-[12px] text-[#8E9299]">
          <span className="text-emerald-300/90">{filledCount}/{total} filled</span>
          {" • "}
          <span className="text-violet-300/90">{needsReviewCount} needs review</span>
          {" • "}
          <span className="text-amber-300/90">{missingCount} missing</span>
        </p>

        <div className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-[#131416] flex">
          <div
            className="h-full bg-emerald-400 transition-all duration-300"
            style={{ width: `${Math.max(0, filledPct - reviewPct)}%` }}
          />
          <div
            className="h-full bg-violet-400 transition-all duration-300"
            style={{ width: `${reviewPct}%` }}
          />
        </div>
      </div>

      {/* Scrollable Field Rows */}
      <div className="my-4 flex-1 space-y-2.5 overflow-y-auto pr-1">
        {form.fields.map((field) => {
          const badge = SOURCE_BADGE[field.source];
          const isActive = hoveredFieldId === field.id || focusedFieldId === field.id;
          const isFilled = isFieldFilled(field);
          const confColor = !isFilled
            ? "bg-amber-400"
            : field.confidence >= 0.75
            ? "bg-emerald-400"
            : "bg-violet-400";

          return (
            <div
              key={field.id}
              ref={(el) => {
                rowRefs.current[field.id] = el;
              }}
              onMouseEnter={() => onHoverField(field.id)}
              onMouseLeave={() => onHoverField(null)}
              className={`rounded-xl border p-3.5 transition-colors ${
                isActive
                  ? "border-white/[0.24] bg-[#22242A]"
                  : "border-white/[0.07] bg-[#131416] hover:border-white/[0.14]"
              }`}
            >
              {/* Row Top */}
              <div className="flex items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-1.5">
                  <span className="truncate text-[13px] font-medium text-[#F5F5F7]">
                    {field.label}
                  </span>
                  {field.required && (
                    <span className="text-[11px] text-rose-400" title="Required">
                      *
                    </span>
                  )}
                  <button
                    type="button"
                    onClick={() =>
                      setHintFieldId((prev) => (prev === field.id ? null : field.id))
                    }
                    className="rounded-full p-0.5 text-[#8E9299] transition-colors hover:bg-white/[0.06] hover:text-[#F5F5F7]"
                    title="Explain this field (coming in Step 4)"
                    aria-label={`Explain ${field.label}`}
                  >
                    <HelpCircle className="h-3.5 w-3.5" />
                  </button>
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${confColor}`}
                    title={`Confidence: ${Math.round(field.confidence * 100)}%`}
                  />
                  <span
                    className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${badge.className}`}
                  >
                    {badge.label}
                  </span>
                </div>
              </div>

              {hintFieldId === field.id && (
                <p className="mt-2 rounded-lg border border-white/[0.06] bg-[#1C1D20] px-2.5 py-1.5 text-[11px] text-[#8E9299]">
                  {field.explanation ??
                    "Hinglish jargon explainer will connect to Sarvam 105B in Step 4."}
                </p>
              )}

              {/* Input Control */}
              <div className="mt-2.5">
                {field.type === "checkbox" ? (
                  <button
                    type="button"
                    onClick={() => onUpdateField(field.id, field.value !== true)}
                    className={`flex w-full items-center gap-2.5 rounded-lg border px-3 py-2 text-left text-[12px] transition-colors ${
                      field.value === true
                        ? "border-emerald-500/40 bg-emerald-500/10 text-[#F5F5F7]"
                        : "border-white/[0.08] bg-[#1C1D20] text-[#8E9299] hover:border-white/[0.16]"
                    }`}
                  >
                    <span
                      className={`flex h-4 w-4 items-center justify-center rounded border ${
                        field.value === true
                          ? "border-emerald-400 bg-emerald-400 text-[#052e16]"
                          : "border-white/25"
                      }`}
                    >
                      {field.value === true && <Check className="h-3 w-3 stroke-[3]" />}
                    </span>
                    <span>{field.value === true ? "Checked" : "Unchecked"}</span>
                  </button>
                ) : field.type === "radio" && field.options.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {field.options.map((opt) => {
                      const selected = String(field.value ?? "") === opt;
                      return (
                        <button
                          key={opt}
                          type="button"
                          onClick={() => onUpdateField(field.id, opt)}
                          className={`rounded-full border px-3 py-1 text-[12px] font-medium transition-colors ${
                            selected
                              ? "border-white/30 bg-[#FFFFFF] text-[#111214]"
                              : "border-white/[0.10] bg-[#1C1D20] text-[#8E9299] hover:text-[#F5F5F7]"
                          }`}
                        >
                          {opt}
                        </button>
                      );
                    })}
                  </div>
                ) : field.type === "signature" ? (
                  <div className="flex items-center justify-between rounded-lg border border-dashed border-white/[0.12] bg-[#1C1D20] px-3 py-2 text-[12px] text-[#8E9299]">
                    <span className="flex items-center gap-2">
                      <PenTool className="h-3.5 w-3.5 text-violet-300" />
                      {typeof field.value === "string" && field.value.startsWith("data:image/")
                        ? "Signature attached"
                        : "Signature pad coming in next step"}
                    </span>
                  </div>
                ) : (
                  <input
                    ref={(el) => {
                      inputRefs.current[field.id] = el;
                    }}
                    type={
                      field.type === "number"
                        ? "text"
                        : field.type === "date"
                        ? "text"
                        : "text"
                    }
                    inputMode={field.type === "number" ? "tel" : "text"}
                    value={field.value === null ? "" : String(field.value)}
                    placeholder={
                      field.type === "date"
                        ? "DD/MM/YYYY"
                        : `Enter ${field.label.toLowerCase()}`
                    }
                    onFocus={() => onFocusField(field.id)}
                    onBlur={() => {
                      if (focusedFieldId === field.id) onFocusField(null);
                    }}
                    onChange={(e) => onUpdateField(field.id, e.target.value)}
                    className="w-full rounded-lg border border-white/[0.08] bg-[#1C1D20] px-3 py-2 text-[13px] text-[#F5F5F7] placeholder:text-[#6B7078] focus:border-white/[0.28] focus:outline-none"
                  />
                )}
              </div>

              {/* Save to Vault Stub */}
              {field.is_reusable && (
                <button
                  type="button"
                  onClick={() =>
                    setSaveToVaultMap((prev) => ({
                      ...prev,
                      [field.id]: !prev[field.id],
                    }))
                  }
                  className={`mt-2 inline-flex items-center gap-1.5 text-[11px] transition-colors ${
                    saveToVaultMap[field.id]
                      ? "text-emerald-300"
                      : "text-[#8E9299] hover:text-[#F5F5F7]"
                  }`}
                >
                  <BookmarkPlus className="h-3 w-3" />
                  <span>
                    {saveToVaultMap[field.id]
                      ? "Queued for Profile Vault"
                      : "Save to Vault"}
                  </span>
                </button>
              )}
            </div>
          );
        })}
      </div>

      {/* Footer Action */}
      <div className="border-t border-white/[0.08] pt-4">
        {errorMessage && (
          <p className="mb-3 rounded-lg border border-rose-500/25 bg-rose-500/10 px-3 py-2 text-[12px] text-rose-300">
            {errorMessage}
          </p>
        )}

        <motion.button
          type="button"
          whileTap={{ scale: 0.98 }}
          disabled={isApproving}
          onClick={onApprove}
          className="flex w-full items-center justify-center gap-2 rounded-full bg-[#FFFFFF] px-4 py-2.5 text-[13px] font-semibold text-[#111214] shadow-sm transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          {isApproving ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>Generating Filled Form...</span>
            </>
          ) : (
            <>
              <Download className="h-4 w-4" />
              <span>Approve &amp; Download Filled Form</span>
            </>
          )}
        </motion.button>
      </div>
    </aside>
  );
}
