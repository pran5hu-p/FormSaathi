"use client";

import { useEffect, useRef } from "react";
import { motion } from "framer-motion";
import { ChevronLeft, ChevronRight, FileText, Loader2, Upload } from "lucide-react";
import { API_BASE_URL, type CanonicalForm, type FieldSource } from "@/lib/schemas";

interface DocumentViewerProps {
  form: CanonicalForm | null;
  activePage: number;
  onPageChange: (page: number) => void;
  hoveredFieldId: string | null;
  focusedFieldId: string | null;
  onHoverField: (fieldId: string | null) => void;
  onSelectField: (fieldId: string) => void;
  isUploading: boolean;
  isDragging: boolean;
  onDragStateChange: (dragging: boolean) => void;
  onFileDrop: (file: File) => void;
  onOpenPicker: () => void;
}

const BBOX_STYLES: Record<
  FieldSource,
  { border: string; bg: string; activeBg: string; label: string }
> = {
  vault: {
    border: "border-emerald-400/70",
    bg: "bg-emerald-400/10",
    activeBg: "bg-emerald-400/25 shadow-[0_0_0_2px_rgba(52,211,153,0.45)]",
    label: "bg-emerald-500/90 text-[#052e16]",
  },
  voice: {
    border: "border-violet-400/70",
    bg: "bg-violet-400/10",
    activeBg: "bg-violet-400/25 shadow-[0_0_0_2px_rgba(167,139,250,0.45)]",
    label: "bg-violet-500/90 text-white",
  },
  manual: {
    border: "border-sky-400/75",
    bg: "bg-sky-400/10",
    activeBg: "bg-sky-400/25 shadow-[0_0_0_2px_rgba(56,189,248,0.45)]",
    label: "bg-sky-400/95 text-[#082f49]",
  },
  missing: {
    border: "border-amber-400/75",
    bg: "bg-amber-400/10",
    activeBg: "bg-amber-400/25 shadow-[0_0_0_2px_rgba(251,191,36,0.45)]",
    label: "bg-amber-400/95 text-[#451a03]",
  },
};

const SOURCE_TYPE_LABEL: Record<CanonicalForm["source_type"], string> = {
  acroform: "Interactive PDF",
  scanned_pdf: "Scanned PDF",
  image: "Image Form",
};

export function DocumentViewer({
  form,
  activePage,
  onPageChange,
  hoveredFieldId,
  focusedFieldId,
  onHoverField,
  onSelectField,
  isUploading,
  isDragging,
  onDragStateChange,
  onFileDrop,
  onOpenPicker,
}: DocumentViewerProps) {
  const boxRefs = useRef<Record<string, HTMLButtonElement | null>>({});

  useEffect(() => {
    const targetId = hoveredFieldId ?? focusedFieldId;
    if (!targetId) return;
    const el = boxRefs.current[targetId];
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }, [hoveredFieldId, focusedFieldId]);

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    onDragStateChange(true);
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    onDragStateChange(false);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    onDragStateChange(false);
    const file = e.dataTransfer.files?.[0];
    if (file) onFileDrop(file);
  };

  const pageFields = form
    ? form.fields.filter((f) => f.bbox && f.bbox.page === activePage)
    : [];

  return (
    <section
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      className={`flex flex-col gap-4 rounded-2xl border bg-[#1C1D20] p-5 transition-colors ${
        isDragging ? "border-white/35 bg-[#222328]" : "border-white/[0.08]"
      }`}
    >
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2.5">
            <h1 className="truncate text-[16px] font-semibold tracking-tight text-[#F5F5F7]">
              {form ? form.title : "Document Viewer"}
            </h1>
            {form && (
              <span className="shrink-0 rounded-full border border-white/[0.08] bg-[#131416] px-2.5 py-0.5 text-[11px] font-medium text-[#8E9299]">
                {SOURCE_TYPE_LABEL[form.source_type]}
              </span>
            )}
          </div>
          <p className="mt-0.5 truncate text-[12px] text-[#8E9299]">
            {form
              ? `${form.original_filename} · Hover any field row to highlight its region`
              : "Upload a fillable PDF, scanned PDF, or JPG/PNG photo of a printed form."}
          </p>
        </div>

        {form && form.page_count > 1 && (
          <div className="flex items-center gap-1 rounded-full border border-white/[0.08] bg-[#131416] p-1">
            <button
              type="button"
              disabled={activePage <= 1}
              onClick={() => onPageChange(activePage - 1)}
              className="rounded-full p-1 text-[#8E9299] transition-colors hover:bg-[#2A2C30] hover:text-[#F5F5F7] disabled:opacity-30"
              aria-label="Previous page"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
            <span className="px-2 text-[11px] font-medium text-[#F5F5F7]">
              Page {activePage} / {form.page_count}
            </span>
            <button
              type="button"
              disabled={activePage >= form.page_count}
              onClick={() => onPageChange(activePage + 1)}
              className="rounded-full p-1 text-[#8E9299] transition-colors hover:bg-[#2A2C30] hover:text-[#F5F5F7] disabled:opacity-30"
              aria-label="Next page"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </div>

      {/* Viewer Surface */}
      {isUploading ? (
        <div className="flex min-h-[480px] flex-col items-center justify-center rounded-xl border border-white/[0.08] bg-[#131416] p-8 text-center">
          <Loader2 className="h-6 w-6 animate-spin text-violet-300" />
          <p className="mt-4 text-[14px] font-medium text-[#F5F5F7]">
            Extracting form fields...
          </p>
          <p className="mt-1 text-[12px] text-[#8E9299]">
            Normalizing layout into CanonicalFormSchema
          </p>
        </div>
      ) : !form ? (
        <button
          type="button"
          onClick={onOpenPicker}
          className="group flex min-h-[480px] w-full flex-col items-center justify-center rounded-xl border border-dashed border-white/[0.14] bg-[#131416] p-8 text-center transition-colors hover:border-white/[0.28] hover:bg-[#17181C]"
        >
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-white/[0.08] bg-[#1C1D20] transition-transform group-hover:scale-105">
            <Upload className="h-5 w-5 text-[#8E9299] group-hover:text-[#F5F5F7]" />
          </div>
          <p className="mt-4 text-[14px] font-medium text-[#F5F5F7]">
            Drop a PDF or form photo here
          </p>
          <p className="mt-1.5 max-w-sm text-[12px] leading-relaxed text-[#8E9299]">
            Supports interactive AcroForm PDFs, scanned/flat PDFs, and JPG/PNG printed forms.
          </p>
          <span className="mt-5 inline-flex items-center gap-2 rounded-full bg-[#FFFFFF] px-4 py-1.5 text-[12px] font-semibold text-[#111214]">
            <FileText className="h-3.5 w-3.5" />
            Choose File
          </span>
        </button>
      ) : (
        <div className="max-h-[72vh] overflow-auto rounded-xl border border-white/[0.08] bg-[#0C0D0F] p-3">
          <div className="relative mx-auto w-full max-w-[780px] overflow-hidden rounded-lg bg-white shadow-2xl">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={`${API_BASE_URL}/api/forms/${form.form_id}/preview?page=${activePage}`}
              alt={`${form.title} page ${activePage}`}
              className="block h-auto w-full select-none"
              draggable={false}
            />

            {/* Normalized Bounding Box Overlays */}
            {pageFields.map((field) => {
              if (!field.bbox) return null;
              const isHighlighted =
                hoveredFieldId === field.id || focusedFieldId === field.id;
              const style = BBOX_STYLES[field.source];

              const left = `${field.bbox.x1 * 100}%`;
              const top = `${field.bbox.y1 * 100}%`;
              const width = `${(field.bbox.x2 - field.bbox.x1) * 100}%`;
              const height = `${(field.bbox.y2 - field.bbox.y1) * 100}%`;

              return (
                <motion.button
                  key={field.id}
                  ref={(el) => {
                    boxRefs.current[field.id] = el;
                  }}
                  type="button"
                  onMouseEnter={() => onHoverField(field.id)}
                  onMouseLeave={() => onHoverField(null)}
                  onClick={() => onSelectField(field.id)}
                  style={{ left, top, width, height }}
                  animate={
                    isHighlighted
                      ? { scale: [1, 1.03, 1], opacity: 1 }
                      : { scale: 1, opacity: 0.9 }
                  }
                  transition={
                    isHighlighted
                      ? { duration: 0.9, repeat: Infinity, ease: "easeInOut" }
                      : { duration: 0.15 }
                  }
                  className={`absolute rounded-[4px] border transition-colors focus:outline-none ${
                    style.border
                  } ${isHighlighted ? style.activeBg : style.bg}`}
                  title={field.label}
                  aria-label={`Highlight ${field.label}`}
                >
                  {isHighlighted && (
                    <span
                      className={`pointer-events-none absolute -top-5 left-0 whitespace-nowrap rounded px-1.5 py-0.5 text-[10px] font-semibold shadow ${style.label}`}
                    >
                      {field.label}
                    </span>
                  )}
                </motion.button>
              );
            })}
          </div>
        </div>
      )}

      {/* Legend */}
      {form && (
        <div className="flex flex-wrap items-center gap-4 text-[11px] text-[#8E9299]">
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-emerald-400" />
            Vault
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-violet-400" />
            Voice
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-sky-400" />
            Manual
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-amber-400" />
            Missing / Review
          </span>
        </div>
      )}
    </section>
  );
}
