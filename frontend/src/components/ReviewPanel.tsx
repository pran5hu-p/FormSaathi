"use client";

import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import {
  ArrowUp,
  Bookmark,
  Check,
  Download,
  HelpCircle,
  Loader2,
  Mic,
  PenTool,
  Square,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import {
  ExplainFieldResponseSchema,
  SignatureListResponseSchema,
  VoiceFillResponseSchema,
  type CanonicalForm,
  type FieldSource,
  type FormField,
  type SignatureMeta,
} from "@/lib/schemas";

interface ReviewPanelProps {
  form: CanonicalForm | null;
  hasSignature: boolean;
  signatureVersion?: number;
  hoveredFieldId: string | null;
  focusedFieldId: string | null;
  onHoverField: (fieldId: string | null) => void;
  onFocusField: (fieldId: string | null) => void;
  onUpdateField: (fieldId: string, value: string | boolean | null) => void;
  onSchemaReplace: (schema: CanonicalForm) => void;
  onApprove: (saveToVaultFieldIds: string[]) => void;
  isApproving: boolean;
  errorMessage: string | null;
}

const SOURCE_META: Record<FieldSource, { label: string; dot: string }> = {
  vault: { label: "Vault", dot: "bg-emerald-300/90" },
  voice: { label: "Voice", dot: "bg-violet-300/90" },
  manual: { label: "Manual", dot: "bg-sky-300/90" },
  missing: { label: "Missing", dot: "bg-amber-200/80" },
};

function isFieldFilled(field: FormField): boolean {
  if (field.type === "checkbox") {
    return field.value === true;
  }
  return field.value !== null && String(field.value).trim() !== "";
}

export function ReviewPanel({
  form,
  hasSignature,
  signatureVersion = 0,
  hoveredFieldId,
  focusedFieldId,
  onHoverField,
  onFocusField,
  onUpdateField,
  onSchemaReplace,
  onApprove,
  isApproving,
  errorMessage,
}: ReviewPanelProps) {
  const inputRefs = useRef<Record<string, HTMLInputElement | null>>({});
  const rowRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const maxRecordTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const [saveToVaultMap, setSaveToVaultMap] = useState<Record<string, boolean>>({});
  const [savingVaultId, setSavingVaultId] = useState<string | null>(null);
  const [explanations, setExplanations] = useState<Record<string, string>>({});
  const [explainingId, setExplainingId] = useState<string | null>(null);
  const [loadingAudioId, setLoadingAudioId] = useState<string | null>(null);
  const [listeningId, setListeningId] = useState<string | null>(null);
  const [openHintId, setOpenHintId] = useState<string | null>(null);
  const explainAudioRef = useRef<HTMLAudioElement | null>(null);
  const explainAudioCacheRef = useRef<Record<string, string>>({});

  const [isRecording, setIsRecording] = useState(false);
  const [isProcessingVoice, setIsProcessingVoice] = useState(false);
  const [quickText, setQuickText] = useState("");
  const [transcript, setTranscript] = useState<string | null>(null);
  const [detectedLang, setDetectedLang] = useState<string | null>(null);
  const [agentReply, setAgentReply] = useState<string | null>(null);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [isMuted, setIsMuted] = useState(false);
  const [savedSignatures, setSavedSignatures] = useState<SignatureMeta[]>([]);
  const [sigDataUrls, setSigDataUrls] = useState<Record<string, string>>({});

  useEffect(() => {
    let cancelled = false;
    void apiFetch("/api/vault/signatures", { cache: "no-store" })
      .then((res) => (res.ok ? res.json() : null))
      .then(async (json) => {
        if (cancelled || !json) return;
        const parsed = SignatureListResponseSchema.safeParse(json);
        if (!parsed.success) return;
        const sigs = parsed.data.signatures;
        setSavedSignatures(sigs);

        // Preload data URLs so the dropdown immediately reflects Vault/AI-selected signatures
        const entries = await Promise.all(
          sigs.map(async (sig) => {
            try {
              const r = await apiFetch(`/api/vault/signatures/${sig.id}`, {
                cache: "no-store",
              });
              if (!r.ok) return null;
              const blob = await r.blob();
              const dataUrl = await new Promise<string | null>((resolve) => {
                const reader = new FileReader();
                reader.onloadend = () =>
                  resolve(typeof reader.result === "string" ? reader.result : null);
                reader.onerror = () => resolve(null);
                reader.readAsDataURL(blob);
              });
              return dataUrl ? ([sig.id, dataUrl] as const) : null;
            } catch {
              return null;
            }
          })
        );
        if (cancelled) return;
        const nextUrls: Record<string, string> = {};
        for (const entry of entries) {
          if (entry) nextUrls[entry[0]] = entry[1];
        }
        setSigDataUrls(nextUrls);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [hasSignature, signatureVersion]);

  async function fetchSignatureDataUrl(sigId: string): Promise<string | null> {
    if (sigDataUrls[sigId]) return sigDataUrls[sigId];
    try {
      const res = await apiFetch(`/api/vault/signatures/${sigId}`, { cache: "no-store" });
      if (!res.ok) return null;
      const blob = await res.blob();
      const dataUrl = await new Promise<string | null>((resolve) => {
        const reader = new FileReader();
        reader.onloadend = () =>
          resolve(typeof reader.result === "string" ? reader.result : null);
        reader.onerror = () => resolve(null);
        reader.readAsDataURL(blob);
      });
      if (dataUrl) {
        setSigDataUrls((prev) => ({ ...prev, [sigId]: dataUrl }));
      }
      return dataUrl;
    } catch {
      return null;
    }
  }

  async function handleSelectSignatureForField(fieldId: string, sigId: string) {
    if (!sigId) {
      onUpdateField(fieldId, null);
      return;
    }
    const dataUrl = await fetchSignatureDataUrl(sigId);
    if (dataUrl) {
      onUpdateField(fieldId, dataUrl);
    }
  }

  useEffect(() => {
    if (!focusedFieldId) return;
    const row = rowRefs.current[focusedFieldId];
    if (row) row.scrollIntoView({ behavior: "smooth", block: "nearest" });
    const input = inputRefs.current[focusedFieldId];
    if (input) input.focus();
  }, [focusedFieldId]);

  async function submitVoicePayload(body: FormData) {
    if (!form) return;
    body.set("include_audio", isMuted ? "false" : "true");
    setVoiceError(null);
    setIsProcessingVoice(true);
    try {
      const res = await apiFetch(`/api/forms/${form.form_id}/voice`, {
        method: "POST",
        body,
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Voice extraction failed." }));
        throw new Error(typeof err.detail === "string" ? err.detail : "Voice extraction failed.");
      }
      const parsed = VoiceFillResponseSchema.safeParse(await res.json());
      if (!parsed.success) throw new Error("Unexpected voice response.");

      onSchemaReplace(parsed.data.schema_data);
      setTranscript(parsed.data.transcript);
      setDetectedLang(parsed.data.detected_language);
      setAgentReply(parsed.data.agent_reply);

      if (!isMuted && parsed.data.audio_base64) {
        const audio = new Audio(`data:audio/wav;base64,${parsed.data.audio_base64}`);
        void audio.play().catch(() => undefined);
      }
    } catch (err) {
      setVoiceError(err instanceof Error ? err.message : "Voice extraction failed.");
    } finally {
      setIsProcessingVoice(false);
    }
  }

  function stopRecording() {
    if (maxRecordTimerRef.current) {
      clearTimeout(maxRecordTimerRef.current);
      maxRecordTimerRef.current = null;
    }
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
      mediaRecorderRef.current.stop();
    }
    setIsRecording(false);
  }

  async function handleToggleRecording() {
    if (isRecording) {
      stopRecording();
      return;
    }

    setVoiceError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const preferredMime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : MediaRecorder.isTypeSupported("audio/webm")
        ? "audio/webm"
        : MediaRecorder.isTypeSupported("audio/mp4")
        ? "audio/mp4"
        : undefined;
      const recorder = preferredMime
        ? new MediaRecorder(stream, { mimeType: preferredMime })
        : new MediaRecorder(stream);

      audioChunksRef.current = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) audioChunksRef.current.push(e.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        const actualMime = recorder.mimeType || preferredMime || "audio/webm";
        const ext = actualMime.includes("mp4")
          ? "m4a"
          : actualMime.includes("ogg")
          ? "ogg"
          : "webm";
        const blob = new Blob(audioChunksRef.current, { type: actualMime });
        if (blob.size < 500) {
          setVoiceError("Recording was too short. Please speak for at least 1 second.");
          return;
        }
        const fd = new FormData();
        fd.append("audio", blob, `ramble.${ext}`);
        void submitVoicePayload(fd);
      };

      mediaRecorderRef.current = recorder;
      recorder.start(250);
      setIsRecording(true);
      // Auto-stop at 28s to stay safely under Sarvam REST STT's 30s limit
      maxRecordTimerRef.current = setTimeout(() => {
        stopRecording();
      }, 28000);
    } catch {
      setVoiceError("Mic access blocked — type in the box below instead.");
    }
  }

  function handleQuickTextSubmit(e: React.FormEvent) {
    e.preventDefault();
    const cleaned = quickText.trim();
    if (!cleaned) return;
    const fd = new FormData();
    fd.append("transcript", cleaned);
    setQuickText("");
    void submitVoicePayload(fd);
  }

  async function handleExplainField(fieldId: string) {
    if (!form) return;
    if (openHintId === fieldId) {
      setOpenHintId(null);
      return;
    }
    setOpenHintId(fieldId);
    if (explanations[fieldId]) return;

    setExplainingId(fieldId);
    try {
      const res = await apiFetch(`/api/forms/${form.form_id}/explain-field`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ field_id: fieldId }),
      });
      if (!res.ok) return;
      const parsed = ExplainFieldResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setExplanations((prev) => ({
          ...prev,
          [fieldId]: parsed.data.explanation,
        }));
      }
    } finally {
      setExplainingId(null);
    }
  }

  async function handleListenExplanation(fieldId: string) {
    if (!form) return;
    if (listeningId === fieldId && explainAudioRef.current) {
      explainAudioRef.current.pause();
      explainAudioRef.current = null;
      setListeningId(null);
      return;
    }
    if (loadingAudioId === fieldId) return;

    // Play instantly from in-memory cache on repeat clicks
    const cachedB64 = explainAudioCacheRef.current[fieldId];
    if (cachedB64) {
      if (explainAudioRef.current) explainAudioRef.current.pause();
      const audio = new Audio(`data:audio/wav;base64,${cachedB64}`);
      explainAudioRef.current = audio;
      audio.onended = () => setListeningId(null);
      audio.onerror = () => setListeningId(null);
      setListeningId(fieldId);
      await audio.play().catch(() => setListeningId(null));
      return;
    }

    setLoadingAudioId(fieldId);
    try {
      const res = await apiFetch(`/api/forms/${form.form_id}/explain-field`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ field_id: fieldId, with_audio: true }),
      });
      if (!res.ok) return;
      const parsed = ExplainFieldResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setExplanations((prev) => ({ ...prev, [fieldId]: parsed.data.explanation }));
        if (parsed.data.audio_base64) {
          explainAudioCacheRef.current[fieldId] = parsed.data.audio_base64;
          if (explainAudioRef.current) explainAudioRef.current.pause();
          const audio = new Audio(`data:audio/wav;base64,${parsed.data.audio_base64}`);
          explainAudioRef.current = audio;
          audio.onended = () => setListeningId(null);
          audio.onerror = () => setListeningId(null);
          setLoadingAudioId(null);
          setListeningId(fieldId);
          await audio.play().catch(() => setListeningId(null));
          return;
        }
      }
    } finally {
      setLoadingAudioId(null);
    }
  }

  async function handleToggleSaveToVault(field: FormField) {
    const key = field.target_ref.trim().toLowerCase().replace(/\s+/g, "_");
    const nextSaved = !saveToVaultMap[field.id];
    setSavingVaultId(field.id);
    try {
      if (nextSaved) {
        const res = await apiFetch("/api/vault", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            entries: [{ key, label: field.label, value: String(field.value ?? "").trim() }],
          }),
        });
        if (res.ok) {
          setSaveToVaultMap((prev) => ({ ...prev, [field.id]: true }));
        }
      } else {
        const res = await apiFetch(`/api/vault/${encodeURIComponent(key)}`, {
          method: "DELETE",
        });
        if (res.ok || res.status === 404) {
          setSaveToVaultMap((prev) => ({ ...prev, [field.id]: false }));
        }
      }
    } finally {
      setSavingVaultId(null);
    }
  }

  if (!form) {
    return (
      <aside className="flex flex-1 flex-col justify-between px-8 py-8">
        <div>
          <h2 className="text-[16px] font-medium tracking-tight text-[#F4F4F5]">
            Review &amp; Voice
          </h2>
          <p className="mt-2 max-w-sm text-[13px] leading-relaxed text-[#8E9299]">
            Upload a PDF or image form on the left. Known details auto-fill from your
            Vault, and you can dictate everything else in one voice note.
          </p>

          <div className="mt-8 border-t border-white/[0.06] pt-5 text-[12px] text-[#5E626A]">
            <p className="text-[#8E9299]">Quick test</p>
            <p className="mt-1 leading-relaxed">
              Click the{" "}
              <span className="font-medium text-emerald-300/90">Try Sample Form</span>{" "}
              button on the left (or{" "}
              <span className="font-medium text-[#F4F4F5]/90">Try Sample</span> in the top
              bar) to quick test FormSathi with our preloaded sample form — preview extraction,
              bounding boxes, voice filling, and download.
            </p>
          </div>
        </div>

        <button
          type="button"
          disabled
          className="mt-10 w-full rounded-full bg-[#F4F4F5] py-2.5 text-[13px] font-medium text-[#0E0E10] opacity-25 cursor-not-allowed"
        >
          Approve &amp; Download PDF
        </button>
      </aside>
    );
  }

  const total = form.fields.length;
  const filledCount = form.fields.filter(isFieldFilled).length;
  const filledPct = total > 0 ? (filledCount / total) * 100 : 0;

  const selectedVaultIds = Object.entries(saveToVaultMap)
    .filter(([, checked]) => checked)
    .map(([id]) => id);

  return (
    <aside className="flex flex-1 flex-col min-h-0">
      {/* Top Editorial Header + Whisper-Thin 2px Progress Bar */}
      <div className="px-7 pt-6 pb-4">
        <div className="flex items-center justify-between gap-3">
          <h2 className="truncate text-[16px] font-medium tracking-tight text-[#F4F4F5]">
            {form.title}
          </h2>
          <span className="shrink-0 rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 py-0.5 text-[11px] tabular-nums text-[#8E9299]">
            {filledCount} of {total} ready
          </span>
        </div>

        <div className="mt-3.5 h-[2px] w-full overflow-hidden rounded-full bg-white/[0.08]">
          <motion.div
            className="h-full rounded-full bg-[#7FB098]"
            initial={false}
            animate={{ width: `${filledPct}%` }}
            transition={{ duration: 0.35, ease: [0.22, 1, 0.36, 1] }}
          />
        </div>
      </div>

      {/* Unboxed Inline Editorial Field Rows */}
      <div className="flex-1 overflow-y-auto px-7">
        {form.fields.map((field) => {
          const meta = SOURCE_META[field.source];
          const isActive = hoveredFieldId === field.id || focusedFieldId === field.id;
          const isFilled = isFieldFilled(field);

          return (
            <div
              key={field.id}
              ref={(el) => {
                rowRefs.current[field.id] = el;
              }}
              onMouseEnter={() => onHoverField(field.id)}
              onMouseLeave={() => onHoverField(null)}
              onClick={() => onFocusField(field.id)}
              className={`border-b border-white/[0.06] py-3.5 transition-colors ${
                isActive ? "bg-white/[0.03] -mx-3 px-3 rounded-lg border-b-transparent" : "hover:bg-white/[0.02] -mx-3 px-3 rounded-lg"
              }`}
            >
              {/* Main Horizontal Row: Label | Inline Input | Status */}
              <div className="grid grid-cols-12 items-center gap-3">
                {/* Left: Label + ? */}
                <div className="col-span-4 flex min-w-0 items-center gap-1.5">
                  <span className="truncate text-[12px] text-[#8E9299]">
                    {field.label}
                  </span>
                  {field.required && (
                    <span className="text-[10px] text-amber-200/70" title="Required">
                      *
                    </span>
                  )}
                  <button
                    type="button"
                    onClick={() => void handleExplainField(field.id)}
                    className="shrink-0 text-white/35 transition-colors hover:text-white/75"
                    title="Explain this field"
                    aria-label={`Explain ${field.label}`}
                  >
                    <HelpCircle className="h-3.5 w-3.5 stroke-[1.6]" />
                  </button>
                </div>

                {/* Middle: Borderless Inline Input */}
                <div className="col-span-6 min-w-0">
                  {field.type === "checkbox" ? (
                    <button
                      type="button"
                      onClick={() => onUpdateField(field.id, field.value !== true)}
                      className="inline-flex items-center gap-2 text-[13px] text-[#F4F4F5] transition-opacity hover:opacity-85"
                    >
                      <span
                        className={`flex h-4 w-4 items-center justify-center rounded border transition-colors ${
                          field.value === true
                            ? "border-emerald-300/70 bg-emerald-300/20 text-emerald-200"
                            : "border-white/[0.18] bg-transparent"
                        }`}
                      >
                        {field.value === true && <Check className="h-2.5 w-2.5 stroke-[2.5]" />}
                      </span>
                      <span className={field.value === true ? "text-[#F4F4F5]" : "text-[#5E626A] italic"}>
                        {field.value === true ? "Confirmed" : "Not checked"}
                      </span>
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
                            className={`rounded-full px-2.5 py-0.5 text-[11px] transition-colors ${
                              selected
                                ? "bg-white/[0.14] text-[#F4F4F5] border border-white/[0.2]"
                                : "text-[#5E626A] border border-white/[0.06] hover:text-[#F4F4F5] hover:border-white/[0.14]"
                            }`}
                          >
                            {opt}
                          </button>
                        );
                      })}
                    </div>
                  ) : field.type === "signature" ? (
                    <div className="flex flex-wrap items-center gap-2">
                      {typeof field.value === "string" &&
                        field.value.startsWith("data:image/") && (
                          /* eslint-disable-next-line @next/next/no-img-element */
                          <img
                            src={field.value}
                            alt="Selected signature"
                            className="h-6 rounded bg-white/95 px-2 py-0.5 object-contain"
                          />
                        )}
                      {savedSignatures.length > 0 ? (
                        <select
                          aria-label={`Select signature for ${field.label}`}
                          value={
                            Object.entries(sigDataUrls).find(
                              ([, url]) => url === field.value
                            )?.[0] ?? ""
                          }
                          onChange={(e) =>
                            void handleSelectSignatureForField(field.id, e.target.value)
                          }
                          className="rounded-full border border-white/[0.1] bg-white/[0.04] px-2.5 py-0.5 text-[11px] text-[#F4F4F5] focus:border-white/[0.24] focus:outline-none"
                        >
                          <option value="" className="bg-[#141417] text-[#F4F4F5]">
                            {typeof field.value === "string" &&
                            field.value.startsWith("data:image/")
                              ? "Switch signature..."
                              : "Leave blank"}
                          </option>
                          {savedSignatures.map((sig) => (
                            <option
                              key={sig.id}
                              value={sig.id}
                              className="bg-[#141417] text-[#F4F4F5]"
                            >
                              {sig.label}
                              {sig.is_default ? " (default)" : ""}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span className="inline-flex items-center gap-1.5 text-[12px] italic text-[#5E626A]">
                          <PenTool className="h-3 w-3" />
                          Add in Signature tab
                        </span>
                      )}
                    </div>
                  ) : (
                    <input
                      ref={(el) => {
                        inputRefs.current[field.id] = el;
                      }}
                      type="text"
                      inputMode={field.type === "number" ? "tel" : "text"}
                      value={field.value === null ? "" : String(field.value)}
                      placeholder={field.type === "date" ? "DD/MM/YYYY" : "Empty"}
                      onFocus={() => onFocusField(field.id)}
                      onBlur={() => {
                        if (focusedFieldId === field.id) onFocusField(null);
                      }}
                      onChange={(e) => onUpdateField(field.id, e.target.value)}
                      className="w-full bg-transparent border-b border-transparent py-0.5 text-[13px] text-[#F4F4F5] placeholder:italic placeholder:text-[#5E626A] focus:border-white/[0.28] focus:outline-none transition-colors"
                    />
                  )}
                </div>

                {/* Right: 5px Dot + 1-Word Status */}
                <div className="col-span-2 flex items-center justify-end gap-1.5">
                  <span
                    className={`h-[5px] w-[5px] rounded-full shrink-0 ${meta.dot}`}
                    title={`Confidence: ${Math.round(field.confidence * 100)}%`}
                  />
                  <span className="text-[11px] text-[#5E626A]">{meta.label}</span>
                </div>
              </div>

              {/* Calm Inline ? Explanation Note */}
              {openHintId === field.id && (
                <div className="mt-2.5 ml-1 border-l border-white/[0.12] pl-3 text-[12px] leading-relaxed text-[#8E9299]">
                  {explainingId === field.id ? (
                    <span className="inline-flex items-center gap-1.5 text-[#5E626A]">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      Thinking...
                    </span>
                  ) : (
                    <div className="space-y-1.5">
                      <p>{explanations[field.id] ?? field.explanation ?? "No explanation available."}</p>
                      <button
                        type="button"
                        disabled={loadingAudioId === field.id}
                        onClick={() => void handleListenExplanation(field.id)}
                        className="inline-flex items-center gap-1.5 text-[11px] text-[#8E9299] transition-colors hover:text-[#F4F4F5] disabled:opacity-60"
                      >
                        {loadingAudioId === field.id ? (
                          <>
                            <Loader2 className="h-3 w-3 animate-spin" />
                            <span>Loading audio...</span>
                          </>
                        ) : listeningId === field.id ? (
                          <>
                            <Square className="h-2.5 w-2.5 fill-current text-violet-300" />
                            <span className="text-violet-200">Stop</span>
                          </>
                        ) : (
                          <>
                            <Volume2 className="h-3 w-3 stroke-[1.6]" />
                            <span>Listen</span>
                          </>
                        )}
                      </button>
                    </div>
                  )}
                </div>
              )}

              {/* Subtle Save to Vault Link */}
              {field.type !== "signature" && isFilled && (
                <div className="mt-1.5 grid grid-cols-12">
                  <div className="col-start-5 col-span-8">
                    <button
                      type="button"
                      disabled={savingVaultId === field.id}
                      onClick={() => void handleToggleSaveToVault(field)}
                      className={`inline-flex items-center gap-1 text-[10.5px] transition-colors disabled:opacity-50 ${
                        saveToVaultMap[field.id]
                          ? "text-emerald-300/85"
                          : "text-[#5E626A] hover:text-[#8E9299]"
                      }`}
                    >
                      {savingVaultId === field.id ? (
                        <Loader2 className="h-2.5 w-2.5 animate-spin" />
                      ) : (
                        <Bookmark className={`h-2.5 w-2.5 ${saveToVaultMap[field.id] ? "fill-current" : ""}`} />
                      )}
                      <span>
                        {saveToVaultMap[field.id] ? "Saved to Vault" : "Save to Vault"}
                      </span>
                    </button>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Floating Bottom Command Bar (Ramble Mode) + Primary CTA */}
      <div className="border-t border-white/[0.06] bg-[#0E0E10]/90 backdrop-blur-xl px-7 pt-3.5 pb-5 space-y-3">
        {/* Quiet Reply / Transcript Echo */}
        {(voiceError || agentReply || transcript) && (
          <div className="relative space-y-1 pr-6 text-[11.5px] leading-relaxed">
            <button
              type="button"
              onClick={() => {
                setVoiceError(null);
                setTranscript(null);
                setAgentReply(null);
                setDetectedLang(null);
              }}
              className="absolute -top-0.5 right-0 rounded-full p-1 text-[#5E626A] transition-colors hover:bg-white/[0.06] hover:text-[#F4F4F5]"
              title="Dismiss response"
              aria-label="Dismiss response"
            >
              <X className="h-3 w-3" />
            </button>
            {voiceError && <p className="text-amber-200/85">{voiceError}</p>}
            {transcript && (
              <p className="text-[#5E626A] truncate">
                <span className="text-[#8E9299]">You:</span> {transcript}
              </p>
            )}
            {agentReply && (
              <p className="flex items-start gap-2 text-[#C4C7CE]">
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-violet-300/80" />
                <span className="flex-1">{agentReply}</span>
                {detectedLang && (
                  <span className="shrink-0 text-[10px] text-[#5E626A]">{detectedLang}</span>
                )}
              </p>
            )}
          </div>
        )}

        {/* Frosted Glass Command Pill */}
        <form
          onSubmit={handleQuickTextSubmit}
          className="flex items-center gap-2 rounded-full border border-white/[0.09] bg-white/[0.04] p-1.5 backdrop-blur-md transition-colors focus-within:border-white/[0.18]"
        >
          <motion.button
            type="button"
            whileTap={{ scale: 0.94 }}
            disabled={isProcessingVoice}
            onClick={() => void handleToggleRecording()}
            title={isRecording ? "Stop recording" : "Speak in Ramble Mode"}
            aria-label={isRecording ? "Stop recording" : "Start voice recording"}
            className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-all ${
              isRecording
                ? "bg-violet-400/90 text-[#0E0E10] shadow-[0_0_20px_rgba(167,139,250,0.65)] animate-pulse"
                : "bg-violet-400/15 text-violet-200 shadow-[0_0_14px_rgba(139,92,246,0.22)] hover:bg-violet-400/25"
            }`}
          >
            {isProcessingVoice ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : isRecording ? (
              <Square className="h-3 w-3 fill-current" />
            ) : (
              <Mic className="h-3.5 w-3.5 stroke-[1.75]" />
            )}
          </motion.button>

          <input
            type="text"
            value={quickText}
            onChange={(e) => setQuickText(e.target.value)}
            placeholder="Speak in Hinglish or type..."
            className="flex-1 bg-transparent px-1 text-[13px] text-[#F4F4F5] placeholder:text-[#5E626A] focus:outline-none"
          />

          <button
            type="button"
            onClick={() => setIsMuted((m) => !m)}
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-[#5E626A] transition-colors hover:bg-white/[0.06] hover:text-[#F4F4F5]"
            title={isMuted ? "Unmute TTS" : "Mute TTS"}
            aria-label="Toggle TTS mute"
          >
            {isMuted ? <VolumeX className="h-3.5 w-3.5" /> : <Volume2 className="h-3.5 w-3.5" />}
          </button>

          <button
            type="submit"
            disabled={!quickText.trim() || isProcessingVoice}
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-white/[0.08] text-[#F4F4F5] transition-colors hover:bg-white/[0.16] disabled:opacity-25"
            aria-label="Send transcript"
          >
            <ArrowUp className="h-3.5 w-3.5 stroke-[2]" />
          </button>
        </form>

        {errorMessage && (
          <p className="text-[12px] text-rose-300/90">{errorMessage}</p>
        )}

        {/* Primary Action Button */}
        <motion.button
          type="button"
          whileTap={{ scale: 0.985 }}
          disabled={isApproving}
          onClick={() => onApprove(selectedVaultIds)}
          className="flex w-full items-center justify-center gap-2 rounded-full bg-[#F4F4F5] py-2.5 text-[13px] font-medium text-[#0E0E10] transition-colors hover:bg-white disabled:opacity-50"
        >
          {isApproving ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>Generating PDF...</span>
            </>
          ) : (
            <>
              <Download className="h-3.5 w-3.5 stroke-[1.9]" />
              <span>Approve &amp; Download PDF</span>
            </>
          )}
        </motion.button>
      </div>
    </aside>
  );
}
