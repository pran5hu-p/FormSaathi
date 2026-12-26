"use client";

import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { Loader2, Plus, Save, ShieldCheck, Trash2 } from "lucide-react";
import {
  API_BASE_URL,
  PREFERRED_LANGUAGE_OPTIONS,
  VaultListResponseSchema,
  type VaultEntry,
} from "@/lib/schemas";

export function VaultView() {
  const [entries, setEntries] = useState<VaultEntry[]>([]);
  const [hasSignature, setHasSignature] = useState(false);
  const [preferredLanguage, setPreferredLanguage] = useState("hinglish");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [newLabel, setNewLabel] = useState("");
  const [newValue, setNewValue] = useState("");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  async function loadVault() {
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE_URL}/api/vault`, { cache: "no-store" });
      if (!res.ok) return;
      const parsed = VaultListResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setEntries(parsed.data.entries);
        setHasSignature(parsed.data.has_signature);
        setPreferredLanguage(parsed.data.preferred_language);
      }
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadVault();
  }, []);

  async function handleSaveAll(
    nextEntries: VaultEntry[] = entries,
    nextLanguage: string = preferredLanguage
  ) {
    setSaving(true);
    setStatusMsg(null);
    try {
      const res = await fetch(`${API_BASE_URL}/api/vault`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          entries: nextEntries.map(({ key, label, value }) => ({ key, label, value })),
          preferred_language: nextLanguage,
        }),
      });
      if (!res.ok) throw new Error("Failed to save Vault.");
      const parsed = VaultListResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setEntries(parsed.data.entries);
        setHasSignature(parsed.data.has_signature);
        setPreferredLanguage(parsed.data.preferred_language);
        setStatusMsg("Profile Vault saved.");
      }
    } catch {
      setStatusMsg("Could not save Vault changes.");
    } finally {
      setSaving(false);
    }
  }

  async function handleLanguageChange(nextLang: string) {
    setPreferredLanguage(nextLang);
    setStatusMsg(null);
    try {
      const res = await fetch(`${API_BASE_URL}/api/vault`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ entries: [], preferred_language: nextLang }),
      });
      if (res.ok) {
        const parsed = VaultListResponseSchema.safeParse(await res.json());
        if (parsed.success) {
          setPreferredLanguage(parsed.data.preferred_language);
          setStatusMsg("Preferred language saved ✓");
        }
      }
    } catch {
      setStatusMsg("Could not save language preference.");
    }
  }

  async function handleAddEntry(e: React.FormEvent) {
    e.preventDefault();
    const label = newLabel.trim();
    const value = newValue.trim();
    if (!label || !value) return;
    const key = label
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_|_$/g, "");
    const next = [...entries.filter((item) => item.key !== key), { key, label, value }];
    setNewLabel("");
    setNewValue("");
    await handleSaveAll(next);
  }

  async function handleDelete(key: string) {
    try {
      const res = await fetch(`${API_BASE_URL}/api/vault/${encodeURIComponent(key)}`, {
        method: "DELETE",
      });
      if (!res.ok) return;
      const parsed = VaultListResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setEntries(parsed.data.entries);
        setHasSignature(parsed.data.has_signature);
        setPreferredLanguage(parsed.data.preferred_language);
      }
    } catch {
      setStatusMsg("Could not delete entry.");
    }
  }

  return (
    <section className="mx-auto max-w-3xl rounded-2xl border border-white/[0.08] bg-[#1C1D20] p-6">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] pb-4">
        <div>
          <h1 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight text-[#F5F5F7]">
            <ShieldCheck className="h-5 w-5 text-emerald-400" />
            Profile Vault
          </h1>
          <p className="mt-1 text-[12px] text-[#8E9299]">
            Reusable facts auto-fill future forms instantly and learn new fields on approve.
          </p>
        </div>

        <span
          className={`rounded-full border px-3 py-1 text-[11px] font-medium ${
            hasSignature
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
              : "border-white/[0.08] bg-[#131416] text-[#8E9299]"
          }`}
        >
          {hasSignature ? "Signature Saved" : "No Signature Yet"}
        </span>
      </div>

      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.07] bg-[#131416] p-3.5">
        <div>
          <p className="text-[13px] font-medium text-[#F5F5F7]">Preferred Language</p>
          <p className="text-[11px] text-[#8E9299]">
            Used for explanations, voice replies, and follow-up questions. Forms still fill in English unless you ask otherwise.
          </p>
        </div>
        <select
          value={preferredLanguage}
          onChange={(e) => void handleLanguageChange(e.target.value)}
          className="rounded-lg border border-white/[0.10] bg-[#1C1D20] px-3 py-1.5 text-[12px] text-[#F5F5F7] focus:border-white/[0.24] focus:outline-none"
        >
          {PREFERRED_LANGUAGE_OPTIONS.map((opt) => (
            <option key={opt.code} value={opt.code}>
              {opt.label}
            </option>
          ))}
        </select>
      </div>

      {/* Entries List */}
      {loading ? (
        <div className="flex items-center justify-center py-12 text-[#8E9299]">
          <Loader2 className="h-5 w-5 animate-spin mr-2" />
          Loading Vault...
        </div>
      ) : (
        <div className="mt-5 space-y-2.5">
          {entries.map((entry) => (
            <div
              key={entry.key}
              className="grid grid-cols-1 gap-2 rounded-xl border border-white/[0.07] bg-[#131416] p-3 sm:grid-cols-12 sm:items-center"
            >
              <div className="sm:col-span-4">
                <input
                  type="text"
                  value={entry.label}
                  onChange={(e) =>
                    setEntries((prev) =>
                      prev.map((item) =>
                        item.key === entry.key ? { ...item, label: e.target.value } : item
                      )
                    )
                  }
                  className="w-full rounded-lg border border-transparent bg-transparent px-2 py-1 text-[13px] font-medium text-[#F5F5F7] focus:border-white/[0.14] focus:bg-[#1C1D20] focus:outline-none"
                />
              </div>
              <div className="sm:col-span-7">
                <input
                  type="text"
                  value={entry.value}
                  onChange={(e) =>
                    setEntries((prev) =>
                      prev.map((item) =>
                        item.key === entry.key ? { ...item, value: e.target.value } : item
                      )
                    )
                  }
                  className="w-full rounded-lg border border-white/[0.08] bg-[#1C1D20] px-3 py-1.5 text-[13px] text-[#F5F5F7] focus:border-white/[0.24] focus:outline-none"
                />
              </div>
              <div className="flex justify-end sm:col-span-1">
                <button
                  type="button"
                  onClick={() => void handleDelete(entry.key)}
                  className="rounded-lg p-1.5 text-[#8E9299] transition-colors hover:bg-rose-500/10 hover:text-rose-300"
                  title="Delete entry"
                  aria-label={`Delete ${entry.label}`}
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Add New Fact */}
      <form
        onSubmit={(e) => void handleAddEntry(e)}
        className="mt-5 grid grid-cols-1 gap-2.5 rounded-xl border border-dashed border-white/[0.12] bg-[#131416] p-3.5 sm:grid-cols-12"
      >
        <input
          type="text"
          placeholder="Field label (e.g. Emergency Contact)"
          value={newLabel}
          onChange={(e) => setNewLabel(e.target.value)}
          className="sm:col-span-4 rounded-lg border border-white/[0.08] bg-[#1C1D20] px-3 py-2 text-[13px] text-[#F5F5F7] placeholder:text-[#6B7078] focus:border-white/[0.24] focus:outline-none"
        />
        <input
          type="text"
          placeholder="Value (e.g. 9876543210)"
          value={newValue}
          onChange={(e) => setNewValue(e.target.value)}
          className="sm:col-span-6 rounded-lg border border-white/[0.08] bg-[#1C1D20] px-3 py-2 text-[13px] text-[#F5F5F7] placeholder:text-[#6B7078] focus:border-white/[0.24] focus:outline-none"
        />
        <button
          type="submit"
          className="sm:col-span-2 inline-flex items-center justify-center gap-1.5 rounded-lg bg-[#2A2C30] px-3 py-2 text-[12px] font-medium text-[#F5F5F7] border border-white/[0.08] transition-colors hover:bg-[#34373D]"
        >
          <Plus className="h-3.5 w-3.5" />
          Add
        </button>
      </form>

      {/* Footer Save */}
      <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-white/[0.08] pt-4">
        <span className="text-[12px] text-[#8E9299]">
          {statusMsg ?? "Changes are stored locally in SQLite."}
        </span>
        <motion.button
          type="button"
          whileTap={{ scale: 0.98 }}
          disabled={saving}
          onClick={() => void handleSaveAll()}
          className="inline-flex items-center gap-2 rounded-full bg-[#FFFFFF] px-5 py-2 text-[13px] font-semibold text-[#111214] transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
          Save Changes
        </motion.button>
      </div>
    </section>
  );
}
