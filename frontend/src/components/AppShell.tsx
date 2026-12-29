"use client";

import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { LogOut, RefreshCw, Sparkles, Upload } from "lucide-react";
import { apiFetch, setStoredToken, setUnauthorizedHandler } from "@/lib/api";
import {
  ExtractFormResponseSchema,
  HealthResponseSchema,
  UserPublicSchema,
  VaultListResponseSchema,
  type CanonicalForm,
  type UserPublic,
} from "@/lib/schemas";
import { AuthView } from "./AuthView";
import { DocumentViewer } from "./DocumentViewer";
import { HistoryView } from "./HistoryView";
import { ReviewPanel } from "./ReviewPanel";
import { SignaturePadView } from "./SignaturePadView";
import { VaultView } from "./VaultView";

type NavTab = "forms" | "history" | "vault" | "signature";
type BackendStatus = "checking" | "online" | "offline";

const TABS: { id: NavTab; label: string }[] = [
  { id: "forms", label: "Forms" },
  { id: "history", label: "History" },
  { id: "vault", label: "Vault" },
  { id: "signature", label: "Signature" },
];

function extractFilenameFromHeader(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const match = header.match(/filename="?([^";]+)"?/i);
  return match?.[1] ?? fallback;
}

export function AppShell() {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [authChecking, setAuthChecking] = useState(true);
  const [user, setUser] = useState<UserPublic | null>(null);
  const [activeTab, setActiveTab] = useState<NavTab>("forms");
  const [backendStatus, setBackendStatus] = useState<BackendStatus>("checking");
  const [hasSignature, setHasSignature] = useState(false);
  const [signatureVersion, setSignatureVersion] = useState(0);

  const [form, setForm] = useState<CanonicalForm | null>(null);
  const [activePage, setActivePage] = useState(1);
  const [hoveredFieldId, setHoveredFieldId] = useState<string | null>(null);
  const [focusedFieldId, setFocusedFieldId] = useState<string | null>(null);

  const [isUploading, setIsUploading] = useState(false);
  const [isApproving, setIsApproving] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  function clearSessionState() {
    setStoredToken(null);
    setUser(null);
    setForm(null);
    setHasSignature(false);
    setActiveTab("forms");
    setActivePage(1);
    setHoveredFieldId(null);
    setFocusedFieldId(null);
    setErrorMessage(null);
  }

  async function checkBackendHealth() {
    setBackendStatus("checking");
    try {
      const res = await apiFetch(
        "/api/health",
        { method: "GET", cache: "no-store" },
        { skipUnauthorized: true }
      );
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
      const res = await apiFetch("/api/vault", { cache: "no-store" });
      if (!res.ok) return;
      const parsed = VaultListResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setHasSignature(parsed.data.has_signature);
      }
    } catch {
      // ignore if API is offline
    }
  }

  async function checkCurrentUser() {
    setAuthChecking(true);
    try {
      const res = await apiFetch(
        "/api/auth/me",
        { method: "GET", cache: "no-store" },
        { skipUnauthorized: true }
      );
      if (!res.ok) {
        clearSessionState();
        return;
      }
      const parsed = UserPublicSchema.safeParse(await res.json());
      if (parsed.success) {
        setUser(parsed.data);
        setHasSignature(parsed.data.has_signature);
      } else {
        clearSessionState();
      }
    } catch {
      clearSessionState();
    } finally {
      setAuthChecking(false);
    }
  }

  async function handleLogout() {
    try {
      await apiFetch("/api/auth/logout", { method: "POST" }, { skipUnauthorized: true });
    } catch {
      // still clear local session state
    } finally {
      clearSessionState();
    }
  }

  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearSessionState();
    });
    void checkBackendHealth();
    void checkCurrentUser();
    return () => setUnauthorizedHandler(null);
  }, []);

  async function handleFileUpload(file: File) {
    setErrorMessage(null);
    setIsUploading(true);
    setActiveTab("forms");
    try {
      const formData = new FormData();
      formData.append("file", file);

      const res = await apiFetch("/api/forms/extract", {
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

  async function handleLoadSampleForm() {
    setErrorMessage(null);
    setIsUploading(true);
    setActiveTab("forms");
    try {
      const res = await fetch("/sample_form.png");
      if (!res.ok) {
        throw new Error("Could not load the sample form image.");
      }
      const blob = await res.blob();
      const file = new File([blob], "sample_form.png", {
        type: blob.type || "image/png",
      });
      await handleFileUpload(file);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to load sample form.");
      setIsUploading(false);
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

  function handleMoveFieldBbox(
    fieldId: string,
    bbox: { x1: number; y1: number; x2: number; y2: number; page: number }
  ) {
    setForm((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        fields: prev.fields.map((field) =>
          field.id === fieldId ? { ...field, bbox } : field
        ),
      };
    });
  }

  async function handleApproveAndDownload(saveToVaultFieldIds: string[]) {
    if (!form) return;
    setErrorMessage(null);
    setIsApproving(true);
    try {
      const res = await apiFetch(`/api/forms/${form.form_id}/approve`, {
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
      label: "Checking",
      dotClass: "bg-amber-300/80 animate-pulse",
      textClass: "text-[#8E9299]",
    },
    online: {
      label: "Online",
      dotClass: "bg-emerald-400/90",
      textClass: "text-[#8E9299]",
    },
    offline: {
      label: "Offline",
      dotClass: "bg-rose-400/90",
      textClass: "text-rose-300/80",
    },
  };

  if (authChecking) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#0E0E10] text-[13px] text-[#5E626A] ambient-glow">
        Loading FormSathi...
      </div>
    );
  }

  if (!user) {
    return (
      <AuthView
        onAuthenticated={(loggedInUser) => {
          setUser(loggedInUser);
          setHasSignature(loggedInUser.has_signature);
          void refreshSignatureStatus();
        }}
      />
    );
  }

  return (
    <div className="min-h-screen flex flex-col bg-[#0E0E10]">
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

      {/* Minimal Top Navigation */}
      <header className="sticky top-0 z-30 h-14 border-b border-white/[0.06] bg-[#0E0E10]/80 backdrop-blur-xl">
        <div className="flex h-full w-full items-center justify-between gap-4 px-5 sm:px-7">
          {/* Left: Delicate Logo */}
          <div className="flex items-center gap-2.5 min-w-0">
            <Sparkles className="h-4 w-4 shrink-0 text-white/75 stroke-[1.6]" />
            <div className="flex items-baseline gap-2.5 min-w-0">
              <span className="text-[14px] font-medium tracking-tight text-[#F4F4F5]">
                FormSathi
              </span>
              <span className="hidden lg:inline text-[11px] text-[#5E626A] truncate">
                Phase 1 · PDF &amp; Image Forms
              </span>
            </div>
          </div>

          {/* Center: Quiet Text-Only Tabs */}
          <nav
            aria-label="Workspace navigation"
            className="flex items-center gap-7"
          >
            {TABS.map((tab) => {
              const isActive = activeTab === tab.id;
              if (authChecking) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#0E0E10] text-[13px] text-[#5E626A] ambient-glow">
        Loading FormSathi...
      </div>
    );
  }

  if (!user) {
    return (
      <AuthView
        onAuthenticated={(loggedInUser) => {
          setUser(loggedInUser);
          setHasSignature(loggedInUser.has_signature);
          void refreshSignatureStatus();
        }}
      />
    );
  }

  return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`relative py-1.5 text-[13px] font-medium transition-colors ${
                    isActive
                      ? "text-[#F4F4F5]"
                      : "text-[#8E9299] hover:text-[#F4F4F5]/90"
                  }`}
                >
                  <span>{tab.label}</span>
                  {isActive && (
                    <motion.span
                      layoutId="active-nav-dot"
                      transition={{ type: "spring", stiffness: 460, damping: 36 }}
                      className="absolute left-1/2 -bottom-0.5 h-[3px] w-[3px] -translate-x-1/2 rounded-full bg-[#F4F4F5]"
                    />
                  )}
                </button>
              );
            })}
          </nav>

          {/* Right: Quiet Status Dot + User + Logout + Frosted Glass Upload */}
          <div className="flex items-center gap-3.5">
            <button
              type="button"
              onClick={() => void checkBackendHealth()}
              title="Check backend health"
              className="group flex items-center gap-1.5 text-[12px] transition-opacity hover:opacity-100 opacity-85"
            >
              <span className={`h-1.5 w-1.5 rounded-full ${statusMeta[backendStatus].dotClass}`} />
              <span className={`hidden sm:inline ${statusMeta[backendStatus].textClass}`}>
                {statusMeta[backendStatus].label}
              </span>
              {backendStatus === "checking" && (
                <RefreshCw className="h-3 w-3 animate-spin text-[#5E626A]" />
              )}
            </button>

            <span className="hidden xl:inline max-w-[140px] truncate text-[12px] text-[#5E626A]">
              {user.full_name || user.email}
            </span>

            <button
              type="button"
              onClick={() => void handleLogout()}
              title="Sign out"
              aria-label="Sign out"
              className="flex items-center gap-1 rounded-full px-2.5 py-1 text-[12px] text-[#8E9299] transition-colors hover:bg-white/[0.06] hover:text-[#F4F4F5]"
            >
              <LogOut className="h-3.5 w-3.5 stroke-[1.6]" />
              <span className="hidden sm:inline">Logout</span>
            </button>

            <motion.button
              type="button"
              whileTap={{ scale: 0.98 }}
              disabled={isUploading}
              onClick={() => void handleLoadSampleForm()}
              className="hidden md:flex items-center gap-1.5 rounded-full border border-emerald-400/25 bg-emerald-400/[0.08] px-3 py-1.5 text-[12px] font-medium text-emerald-200 transition-colors hover:bg-emerald-400/[0.15] disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5 stroke-[1.7]" />
              <span>Try Sample</span>
            </motion.button>

            <motion.button
              type="button"
              whileTap={{ scale: 0.98 }}
              disabled={isUploading}
              onClick={() => fileInputRef.current?.click()}
              className="flex items-center gap-1.5 rounded-full border border-white/[0.1] bg-white/[0.06] px-3.5 py-1.5 text-[12px] font-medium text-[#F4F4F5] backdrop-blur-md transition-colors hover:bg-white/[0.12] disabled:opacity-50"
            >
              <Upload className="h-3.5 w-3.5 stroke-[1.75]" />
              <span>{isUploading ? "Extracting..." : "Upload Form"}</span>
            </motion.button>
          </div>
        </div>
      </header>

      {/* Seamless Edge-to-Edge Split Workspace — keep Forms mounted across tab switches */}
      <main className="flex-1 flex flex-col">
        <div
          className={`flex-1 grid grid-cols-1 lg:grid-cols-12 min-h-[calc(100vh-3.5rem)] ${
            activeTab === "forms" ? "" : "hidden"
          }`}
        >
          <div className="lg:col-span-7 border-b lg:border-b-0 lg:border-r border-white/[0.06] flex flex-col">
            <DocumentViewer
              form={form}
              activePage={activePage}
              onPageChange={setActivePage}
              hoveredFieldId={hoveredFieldId}
              focusedFieldId={focusedFieldId}
              onHoverField={setHoveredFieldId}
              onSelectField={(id) => setFocusedFieldId(id)}
              onMoveFieldBbox={handleMoveFieldBbox}
              isUploading={isUploading}
              isDragging={isDragging}
              onDragStateChange={setIsDragging}
              onFileDrop={(file) => void handleFileUpload(file)}
              onOpenPicker={() => fileInputRef.current?.click()}
              onLoadSample={() => void handleLoadSampleForm()}
            />
          </div>
          <div className="lg:col-span-5 flex flex-col lg:h-[calc(100vh-3.5rem)]">
            <ReviewPanel
              key={user.id}
              form={form}
              hasSignature={hasSignature}
              signatureVersion={signatureVersion}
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
        </div>

        <AnimatePresence mode="wait">
          {activeTab === "history" ? (
            <motion.div
              key="history"
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
              className="w-full flex-1 px-6 py-10"
            >
              <HistoryView
                key={user.id}
                onOpenForm={(loadedSchema) => {
                  setForm(loadedSchema);
                  setActivePage(1);
                  setHoveredFieldId(null);
                  setFocusedFieldId(null);
                  setErrorMessage(null);
                  setActiveTab("forms");
                }}
              />
            </motion.div>
          ) : activeTab === "vault" ? (
            <motion.div
              key="vault"
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
              className="w-full flex-1 px-6 py-10"
            >
              <VaultView key={user.id} />
            </motion.div>
          ) : activeTab === "signature" ? (
            <motion.div
              key="signature"
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
              className="w-full flex-1 px-6 py-10"
            >
              <SignaturePadView
                key={user.id}
                hasSignature={hasSignature}
                onSignatureSaved={(hasAny) => {
                  setHasSignature(hasAny);
                  setSignatureVersion((v) => v + 1);
                }}
              />
            </motion.div>
          ) : null}
        </AnimatePresence>
      </main>
    </div>
  );
}
