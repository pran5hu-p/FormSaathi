"use client";

import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import { Eraser, Loader2 } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { SignatureStatusResponseSchema } from "@/lib/schemas";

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
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);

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
      const res = await apiFetch("/api/vault/signature", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ data_url: dataUrl }),
      });
      if (!res.ok) throw new Error("Failed to save signature.");
      const parsed = SignatureStatusResponseSchema.safeParse(await res.json());
      if (parsed.success && parsed.data.has_signature) {
        setStatusMsg("Signature saved.");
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

  useEffect(() => {
    if (!hasSignature) {
      setPreviewUrl(null);
      return;
    }
    let revoked = false;
    let objectUrl: string | null = null;
    void apiFetch(`/api/vault/signature?v=${version}`, { cache: "no-store" })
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
  }, [hasSignature, version]);

  return (
    <section className="mx-auto max-w-xl">
      <div className="border-b border-white/[0.06] pb-5">
        <h1 className="text-[20px] font-medium tracking-tight text-[#F4F4F5]">
          Signature
        </h1>
        <p className="mt-1 text-[13px] text-[#8E9299]">
          Draw once. FormSathi stamps it cleanly onto PDF and image signature lines.
        </p>
      </div>

      {/* Floating Sheet Canvas */}
      <div className="mt-7 overflow-hidden rounded-xl bg-[#FAFAFA] p-2 shadow-[0_24px_60px_rgba(0,0,0,0.5),0_0_0_1px_rgba(255,255,255,0.06)]">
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
      <div className="mt-5 flex items-center justify-between gap-3">
        <button
          type="button"
          onClick={handleClear}
          className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.08] bg-white/[0.03] px-4 py-1.5 text-[12px] text-[#8E9299] transition-colors hover:bg-white/[0.08] hover:text-[#F4F4F5]"
        >
          <Eraser className="h-3.5 w-3.5 stroke-[1.6]" />
          Clear
        </button>

        <motion.button
          type="button"
          whileTap={{ scale: 0.985 }}
          disabled={!hasInk || saving}
          onClick={() => void handleSave()}
          className="inline-flex items-center gap-2 rounded-full bg-[#F4F4F5] px-5 py-2 text-[13px] font-medium text-[#0E0E10] transition-colors hover:bg-white disabled:opacity-35"
        >
          {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          Save Signature
        </motion.button>
      </div>

      {statusMsg && (
        <p className="mt-3 text-[12px] text-emerald-300/85">{statusMsg}</p>
      )}

      {/* Saved Preview */}
      {hasSignature && (
        <div className="mt-10 border-t border-white/[0.06] pt-6">
          <p className="text-[11px] uppercase tracking-wider text-[#5E626A]">
            Saved in Vault
          </p>
          <div className="mt-3 flex items-center justify-center rounded-xl bg-[#FAFAFA] p-4 shadow-[0_12px_32px_rgba(0,0,0,0.4)]">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            {previewUrl && (
              <img
                src={previewUrl}
                alt="Saved user signature"
                className="max-h-20 w-auto object-contain"
              />
            )}
          </div>
        </div>
      )}
    </section>
  );
}
