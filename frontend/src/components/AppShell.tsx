"use client";

import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  FileText,
  PenTool,
  RefreshCw,
  Sparkles,
  Upload,
  UserRound,
} from "lucide-react";
import {
  API_BASE_URL,
  ExtractFormResponseSchema,
  HealthResponseSchema,
  VaultListResponseSchema,
  type CanonicalForm,
} from "@/lib/schemas";
import { DocumentViewer } from "./DocumentViewer";
import { ReviewPanel } from "./ReviewPanel";
import { SignaturePadView } from "./SignaturePadView";
import { VaultView } from "./VaultView";

type NavTab = "forms" | "vault" | "signature";
type BackendStatus = "checking" | "online" | "offline";

const TABS: { id: NavTab; label: string; icon: typeof FileText }[] = [
  { id: "forms", label: "Forms", icon: FileText },
  { id: "vault", label: "Profile Vault", icon: UserRound },
  { id: "signature", label: "Signature", icon: PenTool },
];

function extractFilenameFromHeader(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const match = header.match(/filename="?([^";]+)"?/i);
  return match?.[1] ?? fallback;
}

export function AppShell() {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [activeTab, setActiveTab] = useState<NavTab>("forms");
  const [backendStatus, setBackendStatus] = useState<BackendStatus>("checking");
  const [hasSignature, setHasSignature] = useState(false);

  const [form, setForm] = useState<CanonicalForm | null>(null);
  const [activePage, setActivePage] = useState(1);
  const [hoveredFieldId, setHoveredFieldId] = useState<string | null>(null);
  const [focusedFieldId, setFocusedFieldId] = useState<string | null>(null);

  const [isUploading, setIsUploading] = useState(false);
  const [isApproving, setIsApproving] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  async function checkBackendHealth() {
    setBackendStatus("checking");
    try {
      const res = await fetch(`${API_BASE_URL}/health`, {
        method: "GET",
        cache: "no-store",
      });
      if (!res.ok) {
        setBackendStatus("offline");
        return;
      }
      const data: unknown = await res.json();
      const parsed = HealthResponseSchema.safeParse(data);
      setBackendStatus(parsed.success && parsed.data.status === "ok" ? "online" : "offline");
    } catch {
      setBackendStatus("offline");
    }
  }

  async function refreshSignatureStatus() {
    try {
      const res = await fetch(`${API_BASE_URL}/api/vault`, { cache: "no-store" });
      if (!res.ok) return;
      const parsed = VaultListResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setHasSignature(parsed.data.has_signature);
      }
    } catch {
      // ignore if API is offline
    }
  }

  useEffect(() => {
    void checkBackendHealth();
    void refreshSignatureStatus();
  }, []);

  async function handleFileUpload(file: File) {
    setErrorMessage(null);
    setIsUploading(true);
    setActiveTab("forms");
    try {
      const formData = new FormData();
      formData.append("file", file);

      const res = await fetch(`${API_BASE_URL}/api/forms/extract`, {
        method: "POST",
        body: formData,
      });

      if (!res.ok) {
        const body = await res.json().catch(() => ({ detail: "Upload failed." }));
        throw new Error(typeof body.detail === "string" ? body.detail : "Upload failed.");
      }

      const data: unknown = await res.json();
      const parsed = ExtractFormResponseSchema.safeParse(data);
      if (!parsed.success) {
        throw new Error("Server returned an unexpected schema format.");
      }

      setForm(parsed.data.schema_data);
      setActivePage(1);
      setHoveredFieldId(null);
      setFocusedFieldId(null);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to extract form.");
    } finally {
      setIsUploading(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  }

  function handleUpdateField(fieldId: string, value: string | boolean | null) {
    setForm((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        fields: prev.fields.map((field) => {
          if (field.id !== fieldId) return field;
          const isEmpty =
            field.type === "checkbox"
              ? value !== true
              : value === null || String(value).trim() === "";
          return {
            ...field,
            value: isEmpty ? null : value,
            source: isEmpty ? "missing" : "manual",
            confidence: isEmpty ? 0 : 1,
          };
        }),
      };
    });
  }

  async function handleApproveAndDownload(saveToVaultFieldIds: string[]) {
    if (!form) return;
    setErrorMessage(null);
    setIsApproving(true);
    try {
      const res = await fetch(`${API_BASE_URL}/api/forms/${form.form_id}/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          schema_data: form,
          save_to_vault_field_ids: saveToVaultFieldIds,
        }),
      });

      if (!res.ok) {
        const body = await res.json().catch(() => ({ detail: "Failed to fill form." }));
        throw new Error(typeof body.detail === "string" ? body.detail : "Failed to fill form.");
      }

      const blob = await res.blob();
      const downloadName = extractFilenameFromHeader(
        res.headers.get("Content-Disposition"),
        `filled_${form.original_filename}`
      );
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = downloadName;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to download form.");
    } finally {
      setIsApproving(false);
    }
  }

  const statusMeta: Record<
    BackendStatus,
    { label: string; dotClass: string; textClass: string }
  > = {
    checking: {
      label: "Checking API",
      dotClass: "bg-amber-400 animate-pulse",
      textClass: "text-[#8E9299]",
    },
    online: {
      label: "API Online",
      dotClass: "bg-emerald-400",
      textClass: "text-emerald-300/90",
    },
    offline: {
      label: "API Offline",
      dotClass: "bg-rose-400",
      textClass: "text-rose-300/90",
    },
  };

  return (
    <div className="min-h-screen flex flex-col">
      <input
        ref={fileInputRef}
        type="file"
        accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) void handleFileUpload(file);
        }}
      />

      {/* Header */}
      <header className="sticky top-0 z-30 border-b border-white/[0.08] bg-[#111214]/80 backdrop-blur-xl">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-4 px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-white/[0.12] bg-[#1C1D20] text-[#F5F5F7]">
              <Sparkles className="h-4 w-4 text-violet-300" />
            </div>
            <div className="flex flex-col leading-tight">
              <span className="text-[15px] font-semibold tracking-tight text-[#F5F5F7]">
                FormSathi
              </span>
              <span className="text-[11px] text-[#8E9299]">
                Phase 1 · PDF &amp; Image Forms
              </span>
            </div>
          </div>

          <nav
            aria-label="Workspace navigation"
            className="hidden md:flex items-center rounded-full border border-white/[0.08] bg-[#1C1D20] p-1"
          >
            {TABS.map((tab) => {
              const Icon = tab.icon;
              const isActive = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`relative flex items-center gap-2 rounded-full px-4 py-1.5 text-[13px] font-medium transition-colors ${
                    isActive
                      ? "text-[#F5F5F7]"
                      : "text-[#8E9299] hover:text-[#F5F5F7]"
                  }`}
                >
                  {isActive && (
                    <motion.span
                      layoutId="active-nav-pill"
                      transition={{ type: "spring", stiffness: 420, damping: 32 }}
                      className="absolute inset-0 rounded-full bg-[#2A2C30] border border-white/[0.08]"
                    />
                  )}
                  <Icon className="relative z-10 h-3.5 w-3.5" />
                  <span className="relative z-10">{tab.label}</span>
                </button>
              );
            })}
          </nav>

          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => void checkBackendHealth()}
              title={`Check ${API_BASE_URL}/health`}
              className="flex items-center gap-2 rounded-full border border-white/[0.08] bg-[#1C1D20] px-3 py-1.5 text-[12px] transition-colors hover:border-white/[0.16] active:scale-[0.98]"
            >
              <span className={`h-2 w-2 rounded-full ${statusMeta[backendStatus].dotClass}`} />
              <span className={`hidden sm:inline ${statusMeta[backendStatus].textClass}`}>
                {statusMeta[backendStatus].label}
              </span>
              <RefreshCw
                className={`h-3 w-3 text-[#8E9299] ${
                  backendStatus === "checking" ? "animate-spin" : ""
                }`}
              />
            </button>

            <motion.button
              type="button"
              whileTap={{ scale: 0.98 }}
              disabled={isUploading}
              onClick={() => fileInputRef.current?.click()}
              className="flex items-center gap-2 rounded-full bg-[#FFFFFF] px-4 py-1.5 text-[13px] font-semibold text-[#111214] shadow-sm transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              <Upload className="h-3.5 w-3.5" />
              <span>{isUploading ? "Extracting..." : "Upload Form"}</span>
            </motion.button>
          </div>
        </div>
      </header>

      {/* Main Workspace */}
      <main className="mx-auto w-full max-w-7xl flex-1 px-6 py-6">
        <AnimatePresence mode="wait">
          {activeTab === "forms" ? (
            <motion.div
              key="forms"
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
              className="grid grid-cols-1 gap-6 lg:grid-cols-12 items-start"
            >
              <div className="lg:col-span-7">
                <DocumentViewer
                  form={form}
                  activePage={activePage}
                  onPageChange={setActivePage}
                  hoveredFieldId={hoveredFieldId}
                  focusedFieldId={focusedFieldId}
                  onHoverField={setHoveredFieldId}
                  onSelectField={(id) => setFocusedFieldId(id)}
                  isUploading={isUploading}
                  isDragging={isDragging}
                  onDragStateChange={setIsDragging}
                  onFileDrop={(file) => void handleFileUpload(file)}
                  onOpenPicker={() => fileInputRef.current?.click()}
                />
              </div>
              <div className="lg:col-span-5">
                <ReviewPanel
                  form={form}
                  hasSignature={hasSignature}
                  hoveredFieldId={hoveredFieldId}
                  focusedFieldId={focusedFieldId}
                  onHoverField={setHoveredFieldId}
                  onFocusField={setFocusedFieldId}
                  onUpdateField={handleUpdateField}
                  onSchemaReplace={(next) => setForm(next)}
                  onApprove={(ids) => void handleApproveAndDownload(ids)}
                  isApproving={isApproving}
                  errorMessage={errorMessage}
                />
              </div>
            </motion.div>
          ) : activeTab === "vault" ? (
            <motion.div
              key="vault"
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            >
              <VaultView />
            </motion.div>
          ) : (
            <motion.div
              key="signature"
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            >
              <SignaturePadView
                hasSignature={hasSignature}
                onSignatureSaved={() => setHasSignature(true)}
              />
            </motion.div>
          )}
        </AnimatePresence>
      </main>
    </div>
  );
}
