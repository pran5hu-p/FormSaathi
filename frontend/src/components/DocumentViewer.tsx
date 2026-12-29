"use client";

import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import { ChevronLeft, ChevronRight, FileText, Loader2, Sparkles, Upload } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { type CanonicalForm, type FieldSource } from "@/lib/schemas";

interface DocumentViewerProps {
  form: CanonicalForm | null;
  activePage: number;
  onPageChange: (page: number) => void;
  hoveredFieldId: string | null;
  focusedFieldId: string | null;
  onHoverField: (fieldId: string | null) => void;
  onSelectField: (fieldId: string) => void;
  onMoveFieldBbox: (
    fieldId: string,
    bbox: { x1: number; y1: number; x2: number; y2: number; page: number }
  ) => void;
  isUploading: boolean;
  isDragging: boolean;
  onDragStateChange: (dragging: boolean) => void;
  onFileDrop: (file: File) => void;
  onOpenPicker: () => void;
  onLoadSample: () => void;
}

const BBOX_STYLES: Record<
  FieldSource,
  { border: string; bg: string; activeBg: string; label: string }
> = {
  vault: {
    border: "border-emerald-400/40",
    bg: "bg-emerald-400/[0.12]",
    activeBg:
      "bg-emerald-400/[0.2] border-emerald-300/80 shadow-[0_0_18px_rgba(110,231,183,0.28)]",
    label: "bg-[#141615]/90 text-emerald-200 border border-emerald-400/30",
  },
  voice: {
    border: "border-violet-400/45",
    bg: "bg-violet-400/[0.14]",
    activeBg:
      "bg-violet-400/[0.22] border-violet-300/85 shadow-[0_0_18px_rgba(167,139,250,0.3)]",
    label: "bg-[#15141A]/90 text-violet-200 border border-violet-400/30",
  },
  manual: {
    border: "border-sky-400/40",
    bg: "bg-sky-400/[0.12]",
    activeBg:
      "bg-sky-400/[0.2] border-sky-300/80 shadow-[0_0_18px_rgba(125,211,252,0.28)]",
    label: "bg-[#131619]/90 text-sky-200 border border-sky-400/30",
  },
  missing: {
    border: "border-amber-300/45",
    bg: "bg-amber-300/[0.14]",
    activeBg:
      "bg-amber-300/[0.22] border-amber-200/85 shadow-[0_0_18px_rgba(252,211,77,0.26)]",
    label: "bg-[#191713]/90 text-amber-200 border border-amber-300/30",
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
  onMoveFieldBbox,
  isUploading,
  isDragging,
  onDragStateChange,
  onFileDrop,
  onOpenPicker,
  onLoadSample,
}: DocumentViewerProps) {
  const boxRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const sheetRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<{
    fieldId: string;
    pointerId: number;
    startX: number;
    startY: number;
    origBox: { x1: number; y1: number; x2: number; y2: number; page: number };
    moved: boolean;
  } | null>(null);
  const [draggingFieldId, setDraggingFieldId] = useState<string | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);

  function handleBoxPointerDown(
    e: React.PointerEvent<HTMLButtonElement>,
    fieldId: string,
    bbox: { x1: number; y1: number; x2: number; y2: number; page: number }
  ) {
    if (e.button !== 0) return;
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    dragRef.current = {
      fieldId,
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      origBox: bbox,
      moved: false,
    };
    setDraggingFieldId(fieldId);
    onSelectField(fieldId);
  }

  function handleBoxPointerMove(e: React.PointerEvent<HTMLButtonElement>) {
    const drag = dragRef.current;
    const sheet = sheetRef.current;
    if (!drag || !sheet || drag.pointerId !== e.pointerId) return;

    const dxPx = e.clientX - drag.startX;
    const dyPx = e.clientY - drag.startY;
    if (!drag.moved && Math.hypot(dxPx, dyPx) < 2) return;
    drag.moved = true;

    const rect = sheet.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const dx = dxPx / rect.width;
    const dy = dyPx / rect.height;
    const w = drag.origBox.x2 - drag.origBox.x1;
    const h = drag.origBox.y2 - drag.origBox.y1;

    const x1 = Math.max(0, Math.min(1 - w, drag.origBox.x1 + dx));
    const y1 = Math.max(0, Math.min(1 - h, drag.origBox.y1 + dy));
    onMoveFieldBbox(drag.fieldId, {
      x1: Number(x1.toFixed(4)),
      y1: Number(y1.toFixed(4)),
      x2: Number((x1 + w).toFixed(4)),
      y2: Number((y1 + h).toFixed(4)),
      page: drag.origBox.page,
    });
  }

  function handleBoxPointerUp(e: React.PointerEvent<HTMLButtonElement>) {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    dragRef.current = null;
    setDraggingFieldId(null);
  }

  useEffect(() => {
    if (!form) {
      setPreviewUrl(null);
      return;
    }
    let revoked = false;
    let objectUrl: string | null = null;
    void apiFetch(`/api/forms/${form.form_id}/preview?page=${activePage}`, {
      cache: "no-store",
    })
      .then((res) => (res.ok ? res.blob() : null))
      .then((blob) => {
        if (revoked || !blob) return;
        objectUrl = URL.createObjectURL(blob);
        setPreviewUrl(objectUrl);
      })
      .catch(() => {
        if (!revoked) setPreviewUrl(null);
      });
    return () => {
      revoked = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [form?.form_id, activePage]);

  useEffect(() => {
    // Scroll only on explicit click/focus (never hijack scrolling on hover)
    if (!focusedFieldId) return;
    const el = boxRefs.current[focusedFieldId];
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }, [focusedFieldId]);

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
      className={`flex flex-1 flex-col transition-colors ${
        isDragging ? "bg-white/[0.02]" : "bg-transparent"
      }`}
    >
      {/* Viewer Canvas */}
      {isUploading ? (
        <div className="flex flex-1 min-h-[520px] flex-col items-center justify-center p-10 text-center">
          <Loader2 className="h-5 w-5 animate-spin text-white/50" />
          <p className="mt-4 text-[13px] font-medium text-[#F4F4F5]">
            Extracting fields
          </p>
          <p className="mt-1 text-[12px] text-[#5E626A]">
            Mapping layout into CanonicalFormSchema...
          </p>
        </div>
      ) : !form ? (
        <div
          onClick={onOpenPicker}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              onOpenPicker();
            }
          }}
          className="group flex flex-1 min-h-[520px] w-full cursor-pointer flex-col items-center justify-center p-10 text-center transition-colors hover:bg-white/[0.015]"
        >
          <div className="flex h-11 w-11 items-center justify-center rounded-full border border-white/[0.08] bg-white/[0.03] transition-transform duration-200 group-hover:scale-105 group-hover:border-white/[0.14]">
            <Upload className="h-4 w-4 text-[#8E9299] stroke-[1.6] group-hover:text-[#F4F4F5]" />
          </div>
          <p className="mt-5 text-[14px] font-medium tracking-tight text-[#F4F4F5]">
            Drop a PDF or printed form photo
          </p>
          <p className="mt-1.5 max-w-xs text-[12px] leading-relaxed text-[#5E626A]">
            Interactive AcroForms, scanned PDFs, and JPG/PNG images.
          </p>

          <div className="mt-6 flex flex-wrap items-center justify-center gap-2.5">
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onLoadSample();
              }}
              className="inline-flex items-center gap-1.5 rounded-full bg-[#F4F4F5] px-4 py-1.5 text-[12px] font-medium text-[#0E0E10] shadow-[0_0_20px_rgba(244,244,245,0.12)] transition-all hover:bg-white active:scale-[0.98]"
            >
              <Sparkles className="h-3.5 w-3.5 stroke-[1.8]" />
              Try Sample Form
            </button>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onOpenPicker();
              }}
              className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.1] bg-white/[0.05] px-4 py-1.5 text-[12px] font-medium text-[#F4F4F5] backdrop-blur-md transition-colors hover:bg-white/[0.1]"
            >
              <FileText className="h-3.5 w-3.5 stroke-[1.6]" />
              Browse files
            </button>
          </div>

          <p className="mt-4 text-[11px] text-[#8E9299]">
            No form handy? Click <span className="text-emerald-300/90 font-medium">Try Sample Form</span> to test instantly.
          </p>
        </div>
      ) : (
        <div className="flex flex-1 flex-col">
          {/* Quiet floating meta strip */}
          <div className="flex items-center justify-between gap-4 px-7 pt-5 pb-2">
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="truncate text-[12px] text-[#8E9299]">
                {form.original_filename}
              </span>
              <span className="text-[#5E626A]">·</span>
              <span className="shrink-0 text-[11px] text-[#5E626A]">
                {SOURCE_TYPE_LABEL[form.source_type]}
              </span>
            </div>

            {form.page_count > 1 && (
              <div className="flex items-center gap-1 text-[11px] text-[#8E9299]">
                <button
                  type="button"
                  disabled={activePage <= 1}
                  onClick={() => onPageChange(activePage - 1)}
                  className="rounded-full p-1 transition-colors hover:bg-white/[0.06] hover:text-[#F4F4F5] disabled:opacity-30"
                  aria-label="Previous page"
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                </button>
                <span className="px-1.5 tabular-nums">
                  {activePage} / {form.page_count}
                </span>
                <button
                  type="button"
                  disabled={activePage >= form.page_count}
                  onClick={() => onPageChange(activePage + 1)}
                  className="rounded-full p-1 transition-colors hover:bg-white/[0.06] hover:text-[#F4F4F5] disabled:opacity-30"
                  aria-label="Next page"
                >
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
              </div>
            )}
          </div>

          {/* Floating Sheet */}
          <div className="flex-1 overflow-auto px-7 pt-3 pb-8">
            <div
              ref={sheetRef}
              className="relative mx-auto w-full max-w-[760px] overflow-hidden rounded-xl bg-[#FAFAFA] shadow-[0_28px_80px_rgba(0,0,0,0.6),0_0_0_1px_rgba(255,255,255,0.06)]"
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              {previewUrl && (
                <img
                  src={previewUrl}
                  alt={`${form.title} page ${activePage}`}
                  className="block h-auto w-full select-none"
                  draggable={false}
                />
              )}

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
                    onPointerDown={(e) => handleBoxPointerDown(e, field.id, field.bbox!)}
                    onPointerMove={handleBoxPointerMove}
                    onPointerUp={handleBoxPointerUp}
                    onPointerCancel={handleBoxPointerUp}
                    style={{ left, top, width, height }}
                    animate={
                      draggingFieldId === field.id
                        ? { scale: 1, opacity: 1 }
                        : isHighlighted
                        ? { scale: [1, 1.02, 1], opacity: 1 }
                        : { scale: 1, opacity: 0.88 }
                    }
                    transition={
                      draggingFieldId === field.id
                        ? { duration: 0 }
                        : isHighlighted
                        ? { duration: 1.4, repeat: Infinity, ease: "easeInOut" }
                        : { duration: 0.16 }
                    }
                    className={`absolute touch-none cursor-grab active:cursor-grabbing rounded-[5px] border transition-colors focus:outline-none ${
                      style.border
                    } ${isHighlighted || draggingFieldId === field.id ? style.activeBg : style.bg}`}
                    title={`${field.label} (drag to reposition)`}
                    aria-label={`Highlight or drag ${field.label}`}
                  >
                    {isHighlighted && (
                      <span
                        className={`pointer-events-none absolute -top-6 left-0 whitespace-nowrap rounded-md px-2 py-0.5 text-[10px] font-medium backdrop-blur-md shadow-sm ${style.label}`}
                      >
                        {field.label}
                      </span>
                    )}
                  </motion.button>
                );
              })}
            </div>

            {/* Quiet Legend */}
            <div className="mx-auto mt-5 flex max-w-[760px] flex-wrap items-center justify-center gap-5 text-[11px] text-[#5E626A]">
              <span className="flex items-center gap-1.5">
                <span className="h-[5px] w-[5px] rounded-full bg-emerald-300/80" />
                Vault
              </span>
              <span className="flex items-center gap-1.5">
                <span className="h-[5px] w-[5px] rounded-full bg-violet-300/80" />
                Voice
              </span>
              <span className="flex items-center gap-1.5">
                <span className="h-[5px] w-[5px] rounded-full bg-sky-300/80" />
                Manual
              </span>
              <span className="flex items-center gap-1.5">
                <span className="h-[5px] w-[5px] rounded-full bg-amber-200/80" />
                Missing
              </span>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
