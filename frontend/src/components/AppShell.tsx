"use client";

import { useEffect, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  FileText,
  Mic,
  PenTool,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Upload,
  UserRound,
} from "lucide-react";
import { API_BASE_URL, HealthResponseSchema } from "@/lib/schemas";

type NavTab = "forms" | "vault" | "signature";
type BackendStatus = "checking" | "online" | "offline";

const TABS: { id: NavTab; label: string; icon: typeof FileText }[] = [
  { id: "forms", label: "Forms", icon: FileText },
  { id: "vault", label: "Profile Vault", icon: UserRound },
  { id: "signature", label: "Signature", icon: PenTool },
];

export function AppShell() {
  const [activeTab, setActiveTab] = useState<NavTab>("forms");
  const [backendStatus, setBackendStatus] = useState<BackendStatus>("checking");
  const [lastChecked, setLastChecked] = useState<string | null>(null);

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
      if (parsed.success && parsed.data.status === "ok") {
        setBackendStatus("online");
      } else {
        setBackendStatus("offline");
      }
    } catch {
      setBackendStatus("offline");
    } finally {
      setLastChecked(new Date().toLocaleTimeString());
    }
  }

  useEffect(() => {
    void checkBackendHealth();
  }, []);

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
      {/* Header */}
      <header className="sticky top-0 z-30 border-b border-white/[0.08] bg-[#111214]/80 backdrop-blur-xl">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-4 px-6">
          {/* Logo */}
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

          {/* Segmented Pill Tabs */}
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

          {/* Status & CTA */}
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
              className="flex items-center gap-2 rounded-full bg-[#FFFFFF] px-4 py-1.5 text-[13px] font-semibold text-[#111214] shadow-sm transition-opacity hover:opacity-90"
            >
              <Upload className="h-3.5 w-3.5" />
              <span>Upload Form</span>
            </motion.button>
          </div>
        </div>
      </header>

      {/* Main Split Workspace */}
      <main className="mx-auto w-full max-w-7xl flex-1 px-6 py-8">
        <AnimatePresence mode="wait">
          <motion.div
            key={activeTab}
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            className="grid grid-cols-1 gap-6 lg:grid-cols-12"
          >
            {/* Left Panel: Document Viewer Placeholder */}
            <section className="lg:col-span-7 flex flex-col gap-4 rounded-2xl border border-white/[0.08] bg-[#1C1D20] p-6">
              <div className="flex items-center justify-between">
                <div>
                  <h1 className="text-[18px] font-semibold tracking-tight text-[#F5F5F7]">
                    {activeTab === "forms" && "Document Workspace"}
                    {activeTab === "vault" && "Profile Vault"}
                    {activeTab === "signature" && "Signature Pad"}
                  </h1>
                  <p className="mt-1 text-[13px] text-[#8E9299]">
                    {activeTab === "forms" &&
                      "Interactive PDFs, scanned PDFs, and JPG/PNG form photos will render here with live bounding-box highlights."}
                    {activeTab === "vault" &&
                      "Saved reusable details auto-fill future forms and learn new fields as you review them."}
                    {activeTab === "signature" &&
                      "Draw your signature once to stamp it cleanly onto detected signature lines."}
                  </p>
                </div>
                <span className="rounded-full border border-white/[0.08] bg-[#131416] px-3 py-1 text-[11px] font-medium text-[#8E9299]">
                  Shell Ready
                </span>
              </div>

              <div className="mt-2 flex min-h-[380px] flex-col items-center justify-center rounded-xl border border-dashed border-white/[0.12] bg-[#131416] p-8 text-center">
                <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-white/[0.08] bg-[#1C1D20]">
                  <Upload className="h-5 w-5 text-[#8E9299]" />
                </div>
                <p className="mt-4 text-[14px] font-medium text-[#F5F5F7]">
                  Drop a PDF or form photo to preview
                </p>
                <p className="mt-1.5 max-w-sm text-[12px] leading-relaxed text-[#8E9299]">
                  Phase 1 supports AcroForm PDFs, scanned PDFs, and JPG/PNG images.
                  Adapters and Sarvam APIs will be wired in the next step.
                </p>
              </div>
            </section>

            {/* Right Panel: Review / Connection Card */}
            <aside className="lg:col-span-5 flex flex-col gap-4">
              {/* Backend Connection Card */}
              <div className="rounded-2xl border border-white/[0.08] bg-[#1C1D20] p-6">
                <div className="flex items-center justify-between">
                  <h2 className="text-[14px] font-semibold text-[#F5F5F7]">
                    Backend Connection
                  </h2>
                  <span className="flex items-center gap-1.5 text-[12px]">
                    <span
                      className={`h-2 w-2 rounded-full ${statusMeta[backendStatus].dotClass}`}
                    />
                    <span className={statusMeta[backendStatus].textClass}>
                      {statusMeta[backendStatus].label}
                    </span>
                  </span>
                </div>
                <p className="mt-2 text-[12px] text-[#8E9299]">
                  Endpoint:{" "}
                  <code className="rounded bg-[#131416] px-1.5 py-0.5 font-mono text-[11px] text-[#F5F5F7]">
                    {API_BASE_URL}/health
                  </code>
                </p>
                <div className="mt-4 flex items-center justify-between border-t border-white/[0.08] pt-3 text-[12px] text-[#8E9299]">
                  <span>
                    {lastChecked ? `Last checked at ${lastChecked}` : "Not checked yet"}
                  </span>
                  <button
                    type="button"
                    onClick={() => void checkBackendHealth()}
                    className="text-[#F5F5F7] underline-offset-4 hover:underline"
                  >
                    Re-check
                  </button>
                </div>
              </div>

              {/* Planned HITL Capabilities */}
              <div className="rounded-2xl border border-white/[0.08] bg-[#1C1D20] p-6">
                <h2 className="text-[14px] font-semibold text-[#F5F5F7]">
                  Phase 1 Pipeline
                </h2>
                <ul className="mt-4 space-y-3 text-[13px]">
                  <li className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-[#131416] px-3.5 py-2.5">
                    <span className="flex items-center gap-2.5 text-[#F5F5F7]">
                      <ShieldCheck className="h-4 w-4 text-emerald-400" />
                      Profile Vault Auto-Fill
                    </span>
                    <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
                      Vault
                    </span>
                  </li>
                  <li className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-[#131416] px-3.5 py-2.5">
                    <span className="flex items-center gap-2.5 text-[#F5F5F7]">
                      <Mic className="h-4 w-4 text-violet-400" />
                      One-Shot Ramble Mode
                    </span>
                    <span className="rounded-full bg-violet-500/15 px-2.5 py-0.5 text-[11px] font-medium text-violet-300">
                      Voice
                    </span>
                  </li>
                  <li className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-[#131416] px-3.5 py-2.5">
                    <span className="flex items-center gap-2.5 text-[#F5F5F7]">
                      <FileText className="h-4 w-4 text-amber-400" />
                      HITL Review &amp; Triage
                    </span>
                    <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-300">
                      Gate
                    </span>
                  </li>
                </ul>

                <button
                  type="button"
                  disabled
                  className="mt-5 w-full rounded-full bg-[#FFFFFF] px-4 py-2.5 text-[13px] font-semibold text-[#111214] opacity-40 cursor-not-allowed"
                >
                  Approve &amp; Download Filled Form
                </button>
              </div>
            </aside>
          </motion.div>
        </AnimatePresence>
      </main>
    </div>
  );
}
