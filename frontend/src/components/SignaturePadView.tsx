"use client";

import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import { Eraser, Loader2, PenTool, Save } from "lucide-react";
import { API_BASE_URL, SignatureStatusResponseSchema } from "@/lib/schemas";

interface SignaturePadViewProps {
  hasSignature: boolean;
  onSignatureSaved: () => void;
}

export function SignaturePadView({
  hasSignature,
  onSignatureSaved,
}: SignaturePadViewProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const drawingRef = useRef(false);
  const [hasInk, setHasInk] = useState(false);
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  function getPoint(e: React.PointerEvent<HTMLCanvasElement>) {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const rect = canvas.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) / rect.width) * canvas.width,
      y: ((e.clientY - rect.top) / rect.height) * canvas.height,
    };
  }

  function handlePointerDown(e: React.PointerEvent<HTMLCanvasElement>) {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    canvas.setPointerCapture(e.pointerId);
    const { x, y } = getPoint(e);
    ctx.strokeStyle = "#111827";
    ctx.lineWidth = 3.2;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.beginPath();
    ctx.moveTo(x, y);
    drawingRef.current = true;
  }

  function handlePointerMove(e: React.PointerEvent<HTMLCanvasElement>) {
    if (!drawingRef.current) return;
    const ctx = canvasRef.current?.getContext("2d");
    if (!ctx) return;
    const { x, y } = getPoint(e);
    ctx.lineTo(x, y);
    ctx.stroke();
    setHasInk(true);
  }

  function handlePointerUp() {
    drawingRef.current = false;
  }

  function handleClear() {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    setHasInk(false);
    setStatusMsg(null);
  }

  async function handleSave() {
    const canvas = canvasRef.current;
    if (!canvas || !hasInk) return;
    setSaving(true);
    setStatusMsg(null);
    try {
      const dataUrl = canvas.toDataURL("image/png");
      const res = await fetch(`${API_BASE_URL}/api/vault/signature`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ data_url: dataUrl }),
      });
      if (!res.ok) throw new Error("Failed to save signature.");
      const parsed = SignatureStatusResponseSchema.safeParse(await res.json());
      if (parsed.success && parsed.data.has_signature) {
        setStatusMsg("Signature saved to Vault and ready to stamp!");
        setVersion((v) => v + 1);
        onSignatureSaved();
      }
    } catch {
      setStatusMsg("Could not save signature.");
    } finally {
      setSaving(false);
    }
  }

  useEffect(() => {
    setVersion((v) => v + 1);
  }, [hasSignature]);

  return (
    <section className="mx-auto max-w-2xl rounded-2xl border border-white/[0.08] bg-[#1C1D20] p-6">
      <div className="border-b border-white/[0.08] pb-4">
        <h1 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight text-[#F5F5F7]">
          <PenTool className="h-5 w-5 text-violet-300" />
          Signature Pad
        </h1>
        <p className="mt-1 text-[12px] text-[#8E9299]">
          Draw your signature once. It saves as a transparent PNG and stamps cleanly onto
          signature lines in PDFs and printed form images.
        </p>
      </div>

      {/* Drawing Canvas */}
      <div className="mt-5 overflow-hidden rounded-xl border border-white/[0.12] bg-[#F8FAFC] p-2">
        <canvas
          ref={canvasRef}
          width={640}
          height={220}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerLeave={handlePointerUp}
          className="h-[220px] w-full cursor-crosshair touch-none rounded-lg"
        />
      </div>

      {/* Actions */}
      <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          onClick={handleClear}
          className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.10] bg-[#131416] px-4 py-1.5 text-[12px] font-medium text-[#8E9299] transition-colors hover:border-white/[0.20] hover:text-[#F5F5F7]"
        >
          <Eraser className="h-3.5 w-3.5" />
          Clear
        </button>

        <motion.button
          type="button"
          whileTap={{ scale: 0.98 }}
          disabled={!hasInk || saving}
          onClick={() => void handleSave()}
          className="inline-flex items-center gap-2 rounded-full bg-[#FFFFFF] px-5 py-2 text-[13px] font-semibold text-[#111214] transition-opacity hover:opacity-90 disabled:opacity-40"
        >
          {saving ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Save className="h-3.5 w-3.5" />
          )}
          Save Signature
        </motion.button>
      </div>

      {statusMsg && (
        <p className="mt-3 text-[12px] text-emerald-300">{statusMsg}</p>
      )}

      {/* Saved Preview */}
      {hasSignature && (
        <div className="mt-6 rounded-xl border border-white/[0.08] bg-[#131416] p-4">
          <p className="text-[11px] font-medium uppercase tracking-wide text-[#8E9299]">
            Saved Vault Signature
          </p>
          <div className="mt-2.5 flex items-center justify-center rounded-lg bg-white/95 p-3">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={`${API_BASE_URL}/api/vault/signature?v=${version}`}
              alt="Saved user signature"
              className="max-h-20 w-auto object-contain"
            />
          </div>
        </div>
      )}
    </section>
  );
}
