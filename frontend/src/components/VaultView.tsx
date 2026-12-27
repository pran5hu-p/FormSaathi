"use client";

import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { Loader2, Plus, Trash2 } from "lucide-react";
import { apiFetch } from "@/lib/api";
import {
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
      const res = await apiFetch("/api/vault", { cache: "no-store" });
      if (!res.ok) return;
      const parsed = VaultListResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setEntries(parsed.data.entries);
        setHasSignature(parsed.data.has_signature);
        setPreferredLanguage(parsed.data.preferred_language);
      }
    } catch {
      setStatusMsg("Could not reach backend API.");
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
      const res = await apiFetch("/api/vault", {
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
        setStatusMsg("Saved.");
      }
    } catch {
      setStatusMsg("Could not save changes.");
    } finally {
      setSaving(false);
    }
  }

  async function handleLanguageChange(nextLang: string) {
    setPreferredLanguage(nextLang);
    setStatusMsg(null);
    try {
      const res = await apiFetch("/api/vault", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ entries: [], preferred_language: nextLang }),
      });
      if (res.ok) {
        const parsed = VaultListResponseSchema.safeParse(await res.json());
        if (parsed.success) {
          setPreferredLanguage(parsed.data.preferred_language);
          setStatusMsg("Preferred language saved.");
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
      const res = await apiFetch(`/api/vault/${encodeURIComponent(key)}`, {
        method: "DELETE",
      });
      if (!res.ok) return;
      const parsed = VaultListResponseSchema.safeParse(await res.json());
      if (parsed.success) {
        setEntries(parsed.data.entries);
        setHasSignature(parsed.data.has_signature);
      }
    } catch {
      setStatusMsg("Could not delete entry.");
    }
  }

  return (
    <section className="mx-auto max-w-2xl">
      <div className="flex flex-wrap items-baseline justify-between gap-4 border-b border-white/[0.06] pb-5">
        <div>
          <h1 className="text-[20px] font-medium tracking-tight text-[#F4F4F5]">
            Profile Vault
          </h1>
          <p className="mt-1 text-[13px] text-[#8E9299]">
            Saved facts auto-fill future forms.
          </p>
        </div>

        <span className="inline-flex items-center gap-1.5 text-[12px] text-[#8E9299]">
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              hasSignature ? "bg-emerald-300/90" : "bg-white/20"
            }`}
          />
          {hasSignature ? "Signature saved" : "No signature"}
        </span>
      </div>

      {/* Preferred Language Row */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.06] py-5">
        <div>
          <p className="text-[13px] font-medium text-[#F4F4F5]">Preferred Language</p>
          <p className="mt-0.5 text-[12px] text-[#5E626A]">
            Default for explanations and replies before you speak.
          </p>
        </div>
        <select
          value={preferredLanguage}
          onChange={(e) => void handleLanguageChange(e.target.value)}
          className="rounded-full border border-white/[0.1] bg-white/[0.04] px-3.5 py-1.5 text-[12px] text-[#F4F4F5] backdrop-blur-md focus:border-white/[0.22] focus:outline-none"
        >
          {PREFERRED_LANGUAGE_OPTIONS.map((opt) => (
            <option key={opt.code} value={opt.code} className="bg-[#141417] text-[#F4F4F5]">
              {opt.label}
            </option>
          ))}
        </select>
      </div>

      {/* Entries List (Hairline-Divided) */}
      {loading ? (
        <div className="flex items-center justify-center py-14 text-[13px] text-[#5E626A]">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          Loading...
        </div>
      ) : (
        <div>
          {entries.map((entry) => (
            <div
              key={entry.key}
              className="group grid grid-cols-1 gap-2 border-b border-white/[0.06] py-3 sm:grid-cols-12 sm:items-center transition-colors hover:bg-white/[0.015] -mx-3 px-3 rounded-lg"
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
                  className="w-full bg-transparent text-[12.5px] text-[#8E9299] focus:text-[#F4F4F5] focus:outline-none"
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
                  className="w-full bg-transparent border-b border-transparent py-0.5 text-[13px] text-[#F4F4F5] focus:border-white/[0.25] focus:outline-none"
                />
              </div>
              <div className="flex justify-end sm:col-span-1">
                <button
                  type="button"
                  onClick={() => void handleDelete(entry.key)}
                  className="rounded-full p-1.5 text-[#5E626A] opacity-60 transition-all hover:bg-white/[0.05] hover:text-rose-300 group-hover:opacity-100"
                  title="Delete entry"
                  aria-label={`Delete ${entry.label}`}
                >
                  <Trash2 className="h-3.5 w-3.5 stroke-[1.6]" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Add New Fact */}
      <form
        onSubmit={(e) => void handleAddEntry(e)}
        className="mt-6 flex flex-wrap items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.03] px-4 py-1.5 backdrop-blur-md"
      >
        <input
          type="text"
          placeholder="Label (e.g. Emergency Contact)"
          value={newLabel}
          onChange={(e) => setNewLabel(e.target.value)}
          className="flex-1 min-w-[140px] bg-transparent py-1 text-[13px] text-[#F4F4F5] placeholder:text-[#5E626A] focus:outline-none"
        />
        <span className="hidden sm:inline h-4 w-[1px] bg-white/[0.08]" />
        <input
          type="text"
          placeholder="Value"
          value={newValue}
          onChange={(e) => setNewValue(e.target.value)}
          className="flex-1 min-w-[140px] bg-transparent py-1 text-[13px] text-[#F4F4F5] placeholder:text-[#5E626A] focus:outline-none"
        />
        <button
          type="submit"
          className="inline-flex items-center gap-1 rounded-full bg-white/[0.08] px-3 py-1 text-[12px] font-medium text-[#F4F4F5] transition-colors hover:bg-white/[0.14]"
        >
          <Plus className="h-3 w-3" />
          Add
        </button>
      </form>

      {/* Footer Save */}
      <div className="mt-8 flex flex-wrap items-center justify-between gap-3">
        <span className="text-[12px] text-[#5E626A]">
          {statusMsg ?? "Stored locally in SQLite."}
        </span>
        <motion.button
          type="button"
          whileTap={{ scale: 0.985 }}
          disabled={saving}
          onClick={() => void handleSaveAll()}
          className="inline-flex items-center gap-2 rounded-full bg-[#F4F4F5] px-5 py-2 text-[13px] font-medium text-[#0E0E10] transition-colors hover:bg-white disabled:opacity-50"
        >
          {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          Save Changes
        </motion.button>
      </div>
    </section>
  );
}
