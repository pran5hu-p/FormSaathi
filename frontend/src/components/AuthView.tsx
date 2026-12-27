"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import { Loader2, Sparkles } from "lucide-react";
import { apiFetch, setStoredToken } from "@/lib/api";
import { AuthResponseSchema, type UserPublic } from "@/lib/schemas";

interface AuthViewProps {
  onAuthenticated: (user: UserPublic) => void;
}

export function AuthView({ onAuthenticated }: AuthViewProps) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const endpoint = mode === "signup" ? "/api/auth/signup" : "/api/auth/login";
      const payload =
        mode === "signup"
          ? { email: email.trim(), password, full_name: fullName.trim() }
          : { email: email.trim(), password };

      const res = await apiFetch(
        endpoint,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        },
        { skipUnauthorized: true }
      );

      if (!res.ok) {
        const body = await res.json().catch(() => ({ detail: "Authentication failed." }));
        throw new Error(typeof body.detail === "string" ? body.detail : "Authentication failed.");
      }

      const parsed = AuthResponseSchema.safeParse(await res.json());
      if (!parsed.success) {
        throw new Error("Unexpected authentication response.");
      }
      setStoredToken(parsed.data.access_token);
      onAuthenticated(parsed.data.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen flex flex-col items-center justify-center bg-[#0E0E10] px-6 py-12 ambient-glow">
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
        className="w-full max-w-sm"
      >
        <div className="flex flex-col items-center text-center">
          <Sparkles className="h-5 w-5 text-white/75 stroke-[1.6]" />
          <h1 className="mt-4 text-[22px] font-medium tracking-tight text-[#F4F4F5]">
            FormSathi
          </h1>
          <p className="mt-1.5 text-[13px] text-[#8E9299]">
            {mode === "login"
              ? "Sign in to access your forms, Vault, and signature."
              : "Create an account to keep your forms and Vault private."}
          </p>
        </div>

        {/* Quiet Mode Switcher */}
        <div className="mt-8 flex items-center justify-center gap-8 border-b border-white/[0.06] pb-3">
          {(["login", "signup"] as const).map((tab) => {
            const active = mode === tab;
            return (
              <button
                key={tab}
                type="button"
                onClick={() => {
                  setMode(tab);
                  setError(null);
                }}
                className={`relative pb-1 text-[13px] font-medium transition-colors ${
                  active ? "text-[#F4F4F5]" : "text-[#8E9299] hover:text-[#F4F4F5]/90"
                }`}
              >
                {tab === "login" ? "Sign in" : "Create account"}
                {active && (
                  <motion.span
                    layoutId="auth-mode-dot"
                    className="absolute left-1/2 -bottom-[13px] h-[3px] w-[3px] -translate-x-1/2 rounded-full bg-[#F4F4F5]"
                  />
                )}
              </button>
            );
          })}
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-6 space-y-4">
          {mode === "signup" && (
            <div className="border-b border-white/[0.08] pb-2 focus-within:border-white/[0.28] transition-colors">
              <label className="block text-[11px] text-[#5E626A]">Full Name</label>
              <input
                type="text"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Aarav Sharma"
                className="mt-1 w-full bg-transparent text-[13.5px] text-[#F4F4F5] placeholder:text-[#5E626A]/70 focus:outline-none"
              />
            </div>
          )}

          <div className="border-b border-white/[0.08] pb-2 focus-within:border-white/[0.28] transition-colors">
            <label className="block text-[11px] text-[#5E626A]">Email</label>
            <input
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
              className="mt-1 w-full bg-transparent text-[13.5px] text-[#F4F4F5] placeholder:text-[#5E626A]/70 focus:outline-none"
            />
          </div>

          <div className="border-b border-white/[0.08] pb-2 focus-within:border-white/[0.28] transition-colors">
            <label className="block text-[11px] text-[#5E626A]">Password</label>
            <input
              type="password"
              required
              minLength={mode === "signup" ? 6 : 1}
              autoComplete={mode === "signup" ? "new-password" : "current-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={mode === "signup" ? "At least 6 characters" : "••••••••"}
              className="mt-1 w-full bg-transparent text-[13.5px] text-[#F4F4F5] placeholder:text-[#5E626A]/70 focus:outline-none"
            />
          </div>

          {error && <p className="text-[12px] text-rose-300/90">{error}</p>}

          <motion.button
            type="submit"
            whileTap={{ scale: 0.985 }}
            disabled={loading}
            className="mt-4 flex w-full items-center justify-center gap-2 rounded-full bg-[#F4F4F5] py-2.5 text-[13px] font-medium text-[#0E0E10] transition-colors hover:bg-white disabled:opacity-50"
          >
            {loading && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            <span>{mode === "login" ? "Sign in" : "Create account"}</span>
          </motion.button>
        </form>
      </motion.div>
    </div>
  );
}
