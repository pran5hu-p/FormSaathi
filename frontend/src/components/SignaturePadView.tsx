"use client";

import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import { Check, Eraser, Loader2, Trash2 } from "lucide-react";
import { apiFetch } from "@/lib/api";
import {
  SignatureListResponseSchema,
  SignatureMetaSchema,
  type SignatureMeta,
} from "@/lib/schemas";

interface SignaturePadViewProps {
  hasSignature: boolean;
  onSignatureSaved: (hasAny: boolean) => void;
}

export function SignaturePadView({
  onSignatureSaved,
}: SignaturePadViewProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const drawingRef = useRef(false);
  const [hasInk, setHasInk] = useState(false);
  const [label, setLabel] = useState("");
  const [setAsDefault, setSetAsDefault] = useState(false);
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [signatures, setSignatures] = useState<SignatureMeta[]>([]);
  const [thumbUrls, setThumbUrls] = useState<Record<string, string>>({});
  const [loadingList, setLoadingList] = useState(true);

  async function loadSignatures() {
    setLoadingList(true);
    try {
      const res = await apiFetch("/api/vault/signatures", { cache: "no-store" });
      if (!res.ok) return;
      const parsed = SignatureListResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setSignatures(parsed.data.signatures);
        onSignatureSaved(parsed.data.signatures.length > 0);
      }
    } catch {
      setStatusMsg("Could not load saved signatures.");
    } finally {
      setLoadingList(false);
    }
  }

  useEffect(() => {
    void loadSignatures();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    let revoked = false;
    const created: string[] = [];
    if (signatures.length === 0) {
      setThumbUrls({});
      return;
    }
    void Promise.all(
      signatures.map(async (sig) => {
        try {
          const res = await apiFetch(`/api/vault/signatures/${sig.id}`, {
            cache: "no-store",
          });
          if (!res.ok) return null;
          const url = URL.createObjectURL(await res.blob());
          created.push(url);
          return [sig.id, url] as const;
        } catch {
          return null;
        }
      })
    ).then((pairs) => {
      if (revoked) {
        created.forEach((u) => URL.revokeObjectURL(u));
        return;
      }
      const next: Record<string, string> = {};
      for (const pair of pairs) {
        if (pair) next[pair[0]] = pair[1];
      }
      setThumbUrls(next);
    });
    return () => {
      revoked = true;
      created.forEach((u) => URL.revokeObjectURL(u));
    };
  }, [signatures]);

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
      const res = await apiFetch("/api/vault/signatures", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          data_url: dataUrl,
          label: label.trim() || `Signature ${signatures.length + 1}`,
          is_default: setAsDefault || signatures.length === 0,
        }),
      });
      if (!res.ok) throw new Error("Failed to save signature.");
      const parsed = SignatureMetaSchema.safeParse(await res.json());
      if (parsed.success) {
        setStatusMsg(`Saved "${parsed.data.label}".`);
        setLabel("");
        setSetAsDefault(false);
        handleClear();
        await loadSignatures();
      }
    } catch {
      setStatusMsg("Could not save signature.");
    } finally {
      setSaving(false);
    }
  }

  async function handleSetDefault(sigId: string) {
    setStatusMsg(null);
    try {
      const res = await apiFetch(`/api/vault/signatures/${sigId}/default`, {
        method: "PATCH",
      });
      if (!res.ok) return;
      const parsed = SignatureListResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setSignatures(parsed.data.signatures);
        onSignatureSaved(parsed.data.signatures.length > 0);
        setStatusMsg("Default signature updated.");
      }
    } catch {
      setStatusMsg("Could not update default.");
    }
  }

  async function handleDelete(sigId: string) {
    setStatusMsg(null);
    try {
      const res = await apiFetch(`/api/vault/signatures/${sigId}`, {
        method: "DELETE",
      });
      if (!res.ok) return;
      const parsed = SignatureListResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setSignatures(parsed.data.signatures);
        onSignatureSaved(parsed.data.signatures.length > 0);
        setStatusMsg("Signature removed.");
      }
    } catch {
      setStatusMsg("Could not delete signature.");
    }
  }

  return (
    <section className="mx-auto max-w-xl">
      <div className="border-b border-white/[0.06] pb-5">
        <h1 className="text-[20px] font-medium tracking-tight text-[#F4F4F5]">
          Signatures
        </h1>
        <p className="mt-1 text-[13px] text-[#8E9299]">
          Save multiple signatures (e.g., yours &amp; a parent&apos;s). Pick a default,
          or switch manually / by voice on any form.
        </p>
      </div>

      {/* Label + Default Toggle */}
      <div className="mt-6 flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.06] pb-3 focus-within:border-white/[0.2]">
        <input
          type="text"
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          placeholder="Signature label (e.g. My Signature, Father's Signature)"
          className="flex-1 min-w-[200px] bg-transparent text-[13.5px] text-[#F4F4F5] placeholder:text-[#5E626A] focus:outline-none"
        />
        <button
          type="button"
          onClick={() => setSetAsDefault((d) => !d)}
          className="inline-flex items-center gap-2 text-[12px] text-[#8E9299] hover:text-[#F4F4F5]"
        >
          <span
            className={`flex h-3.5 w-3.5 items-center justify-center rounded border transition-colors ${
              setAsDefault || signatures.length === 0
                ? "border-emerald-300/70 bg-emerald-300/20 text-emerald-200"
                : "border-white/[0.2]"
            }`}
          >
            {(setAsDefault || signatures.length === 0) && (
              <Check className="h-2.5 w-2.5 stroke-[2.5]" />
            )}
          </span>
          Set as default
        </button>
      </div>

      {/* Floating Sheet Canvas */}
      <div className="mt-5 overflow-hidden rounded-xl bg-[#FAFAFA] p-2 shadow-[0_24px_60px_rgba(0,0,0,0.5),0_0_0_1px_rgba(255,255,255,0.06)]">
        <canvas
          ref={canvasRef}
          width={640}
          height={200}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerLeave={handlePointerUp}
          className="h-[200px] w-full cursor-crosshair touch-none rounded-lg"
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

      {/* Saved Signatures List */}
      <div className="mt-10 border-t border-white/[0.06] pt-6">
        <div className="flex items-center justify-between">
          <p className="text-[11px] uppercase tracking-wider text-[#5E626A]">
            Saved in Vault
          </p>
          <span className="text-[11px] tabular-nums text-[#5E626A]">
            {signatures.length} saved
          </span>
        </div>

        {loadingList ? (
          <div className="flex items-center justify-center py-8 text-[12px] text-[#5E626A]">
            <Loader2 className="mr-2 h-3.5 w-3.5 animate-spin" />
            Loading...
          </div>
        ) : signatures.length === 0 ? (
          <p className="mt-4 text-[12.5px] text-[#5E626A]">
            No signatures saved yet. Draw one above to get started.
          </p>
        ) : (
          <div className="mt-3 space-y-1">
            {signatures.map((sig) => (
              <div
                key={sig.id}
                className="flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.06] py-3.5"
              >
                <div className="flex items-center gap-3.5 min-w-0">
                  <div className="flex h-11 w-28 shrink-0 items-center justify-center rounded-lg bg-[#FAFAFA] px-2 py-1">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    {thumbUrls[sig.id] && (
                      <img
                        src={thumbUrls[sig.id]}
                        alt={sig.label}
                        className="max-h-9 w-auto object-contain"
                      />
                    )}
                  </div>
                  <div className="min-w-0">
                    <p className="truncate text-[13px] font-medium text-[#F4F4F5]">
                      {sig.label}
                    </p>
                    {sig.is_default && (
                      <span className="inline-flex items-center gap-1 text-[11px] text-emerald-300/85">
                        <span className="h-[5px] w-[5px] rounded-full bg-emerald-300/90" />
                        Default
                      </span>
                    )}
                  </div>
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  {!sig.is_default && (
                    <button
                      type="button"
                      onClick={() => void handleSetDefault(sig.id)}
                      className="rounded-full border border-white/[0.08] bg-white/[0.03] px-3 py-1 text-[11px] text-[#8E9299] transition-colors hover:bg-white/[0.09] hover:text-[#F4F4F5]"
                    >
                      Set default
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => void handleDelete(sig.id)}
                    className="rounded-full p-1.5 text-[#5E626A] transition-colors hover:bg-white/[0.05] hover:text-rose-300"
                    title={`Delete ${sig.label}`}
                    aria-label={`Delete ${sig.label}`}
                  >
                    <Trash2 className="h-3.5 w-3.5 stroke-[1.6]" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
