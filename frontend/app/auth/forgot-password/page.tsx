"use client";

import React, { useState } from "react";
import Link from "next/link";
import AuthFrame from "@/components/AuthFrame";
import { fetchAndSolvePow } from "@/components/pow";
import { ArrowLeft, Check, Loader2 } from "lucide-react";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sentMessage, setSentMessage] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    const trimmed = email.trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmed)) {
      setError("Enter a valid email address.");
      return;
    }

    setLoading(true);
    try {
      const pow = await fetchAndSolvePow();
      const res = await fetch("/api/auth/forgot-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: trimmed,
          pow_challenge: pow.challenge,
          pow_nonce: pow.nonce,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : "Could not request password reset."
        );
      }
      setSentMessage(
        data?.message ||
          "If an account matches that email, a 30-minute reset link has been sent."
      );
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Password reset request failed."
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthFrame
      footerPrompt={
        <Link
          href="/auth/login/"
          className="inline-flex items-center gap-1.5 font-medium text-[#0066CC] hover:underline"
        >
          <ArrowLeft className="w-3.5 h-3.5" />
          <span>Return to sign in</span>
        </Link>
      }
    >
      <div className="space-y-5">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-[#1D1D1F]">
            Reset your password
          </h1>
          <p className="text-[13px] text-[#6E6E73] mt-1 leading-relaxed">
            Enter the email address associated with your account and we&apos;ll
            send a link to reset your password.
          </p>
        </div>

        {sentMessage ? (
          <div className="p-4 rounded-lg bg-[#F5F5F7] border border-[#E6E8EC] flex items-start gap-2.5 text-[13px] text-[#1D1D1F]">
            <Check className="w-4 h-4 text-[#0E7A4E] shrink-0 mt-0.5" />
            <div className="space-y-1">
              <p className="font-medium">Check your email</p>
              <p className="text-xs text-[#6E6E73] leading-relaxed">
                {sentMessage}
              </p>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-4">
            {error && (
              <div
                role="alert"
                className="p-3 rounded-lg bg-[#FFF5F5] border border-[#FFC9C9] text-xs text-[#C92A2A]"
              >
                {error}
              </div>
            )}

            <div className="space-y-1.5">
              <label
                htmlFor="forgot-email"
                className="block text-[13px] font-medium text-[#425466]"
              >
                Email
              </label>
              <input
                id="forgot-email"
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@company.com"
                className="flat-input w-full h-10 px-3 rounded-lg"
              />
            </div>

            <button
              type="submit"
              disabled={loading}
              className="btn-primary w-full h-10 rounded-lg text-[14px] inline-flex items-center justify-center gap-2"
            >
              {loading && <Loader2 className="w-4 h-4 animate-spin" />}
              <span>Continue</span>
            </button>
          </form>
        )}
      </div>
    </AuthFrame>
  );
}
