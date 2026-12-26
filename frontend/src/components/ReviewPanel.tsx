"use client";

import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import {
  BookmarkPlus,
  Check,
  Download,
  HelpCircle,
  Loader2,
  Mic,
  PenTool,
  Send,
  Square,
  Volume2,
  VolumeX,
} from "lucide-react";
import {
  API_BASE_URL,
  ExplainFieldResponseSchema,
  VoiceFillResponseSchema,
  type CanonicalForm,
  type FieldSource,
  type FormField,
} from "@/lib/schemas";

interface ReviewPanelProps {
  form: CanonicalForm | null;
  hasSignature: boolean;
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
  hasSignature,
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

  const [saveToVaultMap, setSaveToVaultMap] = useState<Record<string, boolean>>({});
  const [savingVaultId, setSavingVaultId] = useState<string | null>(null);
  const [explanations, setExplanations] = useState<Record<string, string>>({});
  const [explainingId, setExplainingId] = useState<string | null>(null);
  const [loadingAudioId, setLoadingAudioId] = useState<string | null>(null);
  const [listeningId, setListeningId] = useState<string | null>(null);
  const [openHintId, setOpenHintId] = useState<string | null>(null);
  const explainAudioRef = useRef<HTMLAudioElement | null>(null);

  const [isRecording, setIsRecording] = useState(false);
  const [isProcessingVoice, setIsProcessingVoice] = useState(false);
  const [quickText, setQuickText] = useState("");
  const [transcript, setTranscript] = useState<string | null>(null);
  const [detectedLang, setDetectedLang] = useState<string | null>(null);
  const [agentReply, setAgentReply] = useState<string | null>(null);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [isMuted, setIsMuted] = useState(false);

  useEffect(() => {
    if (!focusedFieldId) return;
    const row = rowRefs.current[focusedFieldId];
    if (row) row.scrollIntoView({ behavior: "smooth", block: "nearest" });
    const input = inputRefs.current[focusedFieldId];
    if (input) input.focus();
  }, [focusedFieldId]);

  async function submitVoicePayload(body: FormData) {
    if (!form) return;
    setVoiceError(null);
    setIsProcessingVoice(true);
    try {
      const res = await fetch(`${API_BASE_URL}/api/forms/${form.form_id}/voice`, {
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

  async function handleToggleRecording() {
    if (isRecording) {
      mediaRecorderRef.current?.stop();
      setIsRecording(false);
      return;
    }
    setVoiceError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      audioChunksRef.current = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) audioChunksRef.current.push(e.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(audioChunksRef.current, { type: "audio/webm" });
        const fd = new FormData();
        fd.append("audio", blob, "ramble.webm");
        void submitVoicePayload(fd);
      };
      mediaRecorderRef.current = recorder;
      recorder.start();
      setIsRecording(true);
    } catch {
      setVoiceError("Mic access blocked. You can use the quick-text box below.");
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
      const res = await fetch(`${API_BASE_URL}/api/forms/${form.form_id}/explain-field`, {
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

    setLoadingAudioId(fieldId);
    try {
      const res = await fetch(`${API_BASE_URL}/api/forms/${form.form_id}/explain-field`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ field_id: fieldId, with_audio: true }),
      });
      if (!res.ok) return;
      const parsed = ExplainFieldResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setExplanations((prev) => ({ ...prev, [fieldId]: parsed.data.explanation }));
        if (parsed.data.audio_base64) {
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
        const res = await fetch(`${API_BASE_URL}/api/vault`, {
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
        const res = await fetch(`${API_BASE_URL}/api/vault/${encodeURIComponent(key)}`, {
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
      <aside className="flex flex-col gap-4 rounded-2xl border border-white/[0.08] bg-[#1C1D20] p-6">
        <div>
          <h2 className="text-[15px] font-semibold text-[#F5F5F7]">
            HITL Review &amp; Triage
          </h2>
          <p className="mt-1 text-[12px] leading-relaxed text-[#8E9299]">
            Upload a PDF or image form on the left to auto-fill from your Profile Vault,
            speak multiple details in Ramble Mode, and review every bounding box before download.
          </p>
        </div>

        <div className="rounded-xl border border-white/[0.06] bg-[#131416] p-4 text-[12px] text-[#8E9299]">
          <p className="font-medium text-[#F5F5F7]">Try the sample AcroForm PDF</p>
          <p className="mt-1">
            Upload{" "}
            <code className="rounded bg-[#1C1D20] px-1.5 py-0.5 font-mono text-[11px] text-[#F5F5F7]">
              backend/tmp/sample_hostel_leave.pdf
            </code>{" "}
            to test Vault auto-fill, Ramble Mode, and PDF download.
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

  const selectedVaultIds = Object.entries(saveToVaultMap)
    .filter(([, checked]) => checked)
    .map(([id]) => id);

  return (
    <aside className="flex max-h-[84vh] flex-col rounded-2xl border border-white/[0.08] bg-[#1C1D20] p-5">
      {/* Voice / One-Shot Ramble Mode Card */}
      <div className="mb-4 rounded-xl border border-white/[0.08] bg-[#131416] p-3.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span
              className={`h-2 w-2 rounded-full ${
                isRecording
                  ? "bg-amber-400 animate-ping"
                  : isProcessingVoice
                  ? "bg-violet-400 animate-pulse"
                  : "bg-violet-400/70"
              }`}
            />
            <span className="text-[12px] font-semibold text-[#F5F5F7]">
              Ramble Mode
            </span>
            {detectedLang && (
              <span className="rounded-full border border-violet-500/30 bg-violet-500/15 px-2 py-0.5 text-[10px] font-medium text-violet-300">
                {detectedLang}
              </span>
            )}
          </div>

          <button
            type="button"
            onClick={() => setIsMuted((m) => !m)}
            className="rounded-full p-1 text-[#8E9299] transition-colors hover:bg-white/[0.06] hover:text-[#F5F5F7]"
            title={isMuted ? "Unmute Bulbul TTS" : "Mute Bulbul TTS"}
            aria-label="Toggle TTS mute"
          >
            {isMuted ? <VolumeX className="h-3.5 w-3.5" /> : <Volume2 className="h-3.5 w-3.5" />}
          </button>
        </div>

        <div className="mt-2.5 flex items-center gap-2">
          <motion.button
            type="button"
            whileTap={{ scale: 0.96 }}
            disabled={isProcessingVoice}
            onClick={() => void handleToggleRecording()}
            className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-[12px] font-medium transition-colors ${
              isRecording
                ? "bg-amber-400 text-[#111214]"
                : "bg-violet-500/20 text-violet-200 border border-violet-400/30 hover:bg-violet-500/30"
            }`}
          >
            {isProcessingVoice ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : isRecording ? (
              <Square className="h-3 w-3 fill-current" />
            ) : (
              <Mic className="h-3.5 w-3.5" />
            )}
            <span>{isRecording ? "Stop" : "Speak"}</span>
          </motion.button>

          <form onSubmit={handleQuickTextSubmit} className="flex flex-1 items-center gap-1.5">
            <input
              type="text"
              value={quickText}
              onChange={(e) => setQuickText(e.target.value)}
              placeholder="Or type Hinglish / English note..."
              className="w-full rounded-full border border-white/[0.08] bg-[#1C1D20] px-3 py-1.5 text-[12px] text-[#F5F5F7] placeholder:text-[#6B7078] focus:border-white/[0.24] focus:outline-none"
            />
            <button
              type="submit"
              disabled={!quickText.trim() || isProcessingVoice}
              className="rounded-full bg-[#2A2C30] p-1.5 text-[#F5F5F7] border border-white/[0.08] transition-opacity hover:opacity-90 disabled:opacity-40"
              aria-label="Send transcript"
            >
              <Send className="h-3.5 w-3.5" />
            </button>
          </form>
        </div>

        {voiceError && <p className="mt-2 text-[11px] text-amber-300">{voiceError}</p>}

        {transcript && (
          <p className="mt-2 text-[11px] text-[#8E9299]">
            <span className="text-[#F5F5F7]/80 font-medium">Heard:</span> {transcript}
          </p>
        )}
        {agentReply && (
          <p className="mt-1 rounded-lg bg-violet-500/10 border border-violet-500/20 px-2.5 py-1.5 text-[11px] text-violet-200">
            {agentReply}
          </p>
        )}
      </div>

      {/* Triage Progress Header */}
      <div className="pb-3.5 border-b border-white/[0.08]">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-[14px] font-semibold text-[#F5F5F7]">
            HITL Review &amp; Triage
          </h2>
          <span className="text-[12px] font-medium text-[#F5F5F7]">
            {filledCount}/{total} filled
          </span>
        </div>

        <p className="mt-1 text-[11px] text-[#8E9299]">
          <span className="text-emerald-300/90">{filledCount}/{total} filled</span>
          {" • "}
          <span className="text-violet-300/90">{needsReviewCount} needs review</span>
          {" • "}
          <span className="text-amber-300/90">{missingCount} missing</span>
        </p>

        <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-[#131416] flex">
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
      <div className="my-3.5 flex-1 space-y-2.5 overflow-y-auto pr-1">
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
              className={`rounded-xl border p-3 transition-colors ${
                isActive
                  ? "border-white/[0.24] bg-[#22242A]"
                  : "border-white/[0.07] bg-[#131416] hover:border-white/[0.14]"
              }`}
            >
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
                    onClick={() => void handleExplainField(field.id)}
                    className="rounded-full p-0.5 text-[#8E9299] transition-colors hover:bg-white/[0.06] hover:text-[#F5F5F7]"
                    title="Explain this field in Hinglish"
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

              {openHintId === field.id && (
                <div className="mt-2 rounded-lg border border-white/[0.06] bg-[#1C1D20] px-2.5 py-2 text-[11px] leading-relaxed text-[#C9CCD1]">
                  {explainingId === field.id ? (
                    <span className="inline-flex items-center gap-1.5 text-[#8E9299]">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      Explaining...
                    </span>
                  ) : (
                    <>
                      <p>{explanations[field.id] ?? field.explanation ?? "No explanation available."}</p>
                      <button
                        type="button"
                        disabled={loadingAudioId === field.id}
                        onClick={() => void handleListenExplanation(field.id)}
                        className="mt-2 inline-flex items-center gap-1.5 rounded-full border border-violet-500/30 bg-violet-500/15 px-2.5 py-0.5 text-[10px] font-medium text-violet-200 transition-colors hover:bg-violet-500/25 disabled:opacity-70"
                      >
                        {loadingAudioId === field.id ? (
                          <>
                            <Loader2 className="h-3 w-3 animate-spin" />
                            <span>Loading audio...</span>
                          </>
                        ) : listeningId === field.id ? (
                          <>
                            <Square className="h-2.5 w-2.5 fill-current" />
                            <span>Stop Audio</span>
                          </>
                        ) : (
                          <>
                            <Volume2 className="h-3 w-3" />
                            <span>Listen</span>
                          </>
                        )}
                      </button>
                    </>
                  )}
                </div>
              )}

              <div className="mt-2">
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
                  <div className="rounded-lg border border-dashed border-white/[0.12] bg-[#1C1D20] px-3 py-2">
                    {hasSignature || (typeof field.value === "string" && field.value.startsWith("data:image/")) ? (
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[12px] text-emerald-300">Vault signature ready to stamp</span>
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={`${API_BASE_URL}/api/vault/signature`}
                          alt="Saved signature"
                          className="h-8 rounded bg-white px-2 py-0.5 object-contain"
                        />
                      </div>
                    ) : (
                      <span className="flex items-center gap-2 text-[12px] text-[#8E9299]">
                        <PenTool className="h-3.5 w-3.5 text-violet-300" />
                        Draw &amp; save in the Signature tab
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

              {field.type !== "signature" && isFilled && (
                <button
                  type="button"
                  disabled={savingVaultId === field.id}
                  onClick={() => void handleToggleSaveToVault(field)}
                  className={`mt-2 inline-flex items-center gap-1.5 text-[11px] transition-colors disabled:opacity-50 ${
                    saveToVaultMap[field.id]
                      ? "text-emerald-300"
                      : "text-[#8E9299] hover:text-[#F5F5F7]"
                  }`}
                >
                  {savingVaultId === field.id ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <BookmarkPlus className="h-3 w-3" />
                  )}
                  <span>
                    {saveToVaultMap[field.id]
                      ? "Saved to Profile Vault ✓"
                      : "Save to Profile Vault for future forms?"}
                  </span>
                </button>
              )}
            </div>
          );
        })}
      </div>

      {/* Footer Action */}
      <div className="border-t border-white/[0.08] pt-3.5">
        {errorMessage && (
          <p className="mb-3 rounded-lg border border-rose-500/25 bg-rose-500/10 px-3 py-2 text-[12px] text-rose-300">
            {errorMessage}
          </p>
        )}

        <motion.button
          type="button"
          whileTap={{ scale: 0.98 }}
          disabled={isApproving}
          onClick={() => onApprove(selectedVaultIds)}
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
