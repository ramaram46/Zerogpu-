"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import AuthFrame from "@/components/AuthFrame";
import { Check, Loader2 } from "lucide-react";

export default function ResetPasswordPage() {
  const [token, setToken] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [completed, setCompleted] = useState(false);

  useEffect(() => {
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      const urlToken = params.get("token");
      if (urlToken) {
        setToken(urlToken.trim());
      }
    }
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!token.trim() || token.trim().length < 16) {
      setError("Invalid or missing reset token. Open the link from your email.");
      return;
    }
    if (newPassword.length < 8) {
      setError("Password must be at least 8 characters.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }

    setLoading(true);
    try {
      const res = await fetch("/api/auth/reset-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          token: token.trim(),
          new_password: newPassword,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : "Could not reset password."
        );
      }
      setCompleted(true);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Password reset failed.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthFrame
      footerPrompt={
        <Link
          href="/auth/login/"
          className="font-medium text-[#0066CC] hover:underline"
        >
          Return to sign in
        </Link>
      }
    >
      <div className="space-y-5">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-[#1D1D1F]">
            Set a new password
          </h1>
          <p className="text-[13px] text-[#6E6E73] mt-1">
            Choose a password of at least 8 characters.
          </p>
        </div>

        {completed ? (
          <div className="space-y-4">
            <div className="p-4 rounded-lg bg-[#F5F5F7] border border-[#E6E8EC] flex items-start gap-2.5 text-[13px] text-[#1D1D1F]">
              <Check className="w-4 h-4 text-[#0E7A4E] shrink-0 mt-0.5" />
              <div>
                <p className="font-medium">Password updated</p>
                <p className="text-xs text-[#6E6E73] mt-0.5">
                  You can now sign in with your new password.
                </p>
              </div>
            </div>
            <Link
              href="/auth/login/"
              className="btn-primary w-full h-10 rounded-lg text-[14px] inline-flex items-center justify-center"
            >
              Sign in
            </Link>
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
                htmlFor="reset-password"
                className="block text-[13px] font-medium text-[#425466]"
              >
                New password
              </label>
              <input
                id="reset-password"
                type="password"
                required
                minLength={8}
                autoComplete="new-password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="At least 8 characters"
                className="flat-input w-full h-10 px-3 rounded-lg"
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="reset-confirm"
                className="block text-[13px] font-medium text-[#425466]"
              >
                Confirm password
              </label>
              <input
                id="reset-confirm"
                type="password"
                required
                minLength={8}
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="Repeat new password"
                className="flat-input w-full h-10 px-3 rounded-lg"
              />
            </div>

            <button
              type="submit"
              disabled={loading}
              className="btn-primary w-full h-10 rounded-lg text-[14px] inline-flex items-center justify-center gap-2"
            >
              {loading && <Loader2 className="w-4 h-4 animate-spin" />}
              <span>Update password</span>
            </button>
          </form>
        )}
      </div>
    </AuthFrame>
  );
}
