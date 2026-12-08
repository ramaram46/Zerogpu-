"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import AuthFrame from "@/components/AuthFrame";
import { saveAuthSession } from "@/components/api";
import { Check, Loader2 } from "lucide-react";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [ageConfirmed, setAgeConfirmed] = useState(false);
  const [privacyAccepted, setPrivacyAccepted] = useState(false);
  const [termsAccepted, setTermsAccepted] = useState(false);
  const [googleOAuthEnabled, setGoogleOAuthEnabled] = useState<boolean | null>(
    null
  );
  const [googleNotice, setGoogleNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [erasedBanner, setErasedBanner] = useState(false);

  const allConsented = ageConfirmed && privacyAccepted && termsAccepted;

  useEffect(() => {
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      if (params.get("erased") === "1") {
        setErasedBanner(true);
      }
      if (params.get("error") === "google_oauth_failed") {
        setError("Google sign-in could not be completed. Please try again.");
      }
    }
    fetch("/api/auth/challenge", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (typeof d?.google_oauth_enabled === "boolean") {
          setGoogleOAuthEnabled(d.google_oauth_enabled);
        }
      })
      .catch(() => {});
  }, []);

  const handleGoogleLogin = () => {
    setError(null);
    setGoogleNotice(null);
    if (!allConsented) {
      setError(
        "Please confirm you are 18+ and accept both the Privacy Policy and Terms & Conditions."
      );
      return;
    }
    if (googleOAuthEnabled === false) {
      setGoogleNotice(
        "Google Sign-In awaiting GOOGLE_CLIENT_ID in environment settings"
      );
      return;
    }
    window.location.href =
      "/api/auth/google/login?age_confirmed=true&privacy_accepted=true&terms_accepted=true";
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setGoogleNotice(null);

    const trimmedEmail = email.trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmedEmail)) {
      setError("Enter a valid email address.");
      return;
    }
    if (!password) {
      setError("Enter your password.");
      return;
    }
    if (!allConsented) {
      setError(
        "Please confirm you are 18+ and accept both the Privacy Policy and Terms & Conditions."
      );
      return;
    }

    setLoading(true);
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: trimmedEmail,
          password,
          age_confirmed: ageConfirmed,
          privacy_accepted: privacyAccepted,
          terms_accepted: termsAccepted,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : "Invalid email or password."
        );
      }

      saveAuthSession(data.access_token, data.api_key, data.email);
      if (data.is_admin) {
        router.push("/admin/");
      } else {
        router.push("/dashboard/");
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Sign in failed.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthFrame
      footerPrompt={
        <>
          New to ZeroGPU?{" "}
          <Link
            href="/auth/signup/"
            className="font-medium text-[#0066CC] hover:underline"
          >
            Create account
          </Link>
        </>
      }
    >
      <div className="space-y-5">
        <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-[#1D1D1F]">
          Sign in to your account
        </h1>

        {erasedBanner && (
          <div
            role="status"
            className="p-3 rounded-lg bg-[#F5F5F7] border border-[#E6E8EC] flex items-start gap-2.5 text-xs text-[#1D1D1F]"
          >
            <Check className="w-4 h-4 text-[#0E7A4E] shrink-0 mt-0.5" />
            <span>Your account and associated workspace data have been deleted.</span>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="p-3 rounded-lg bg-[#FFF5F5] border border-[#FFC9C9] text-xs text-[#C92A2A]"
          >
            {error}
          </div>
        )}

        {googleNotice && (
          <div
            role="status"
            className="p-3 rounded-lg bg-[#F5F5F7] border border-[#E6E8EC] text-xs text-[#425466]"
          >
            {googleNotice}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label
              htmlFor="login-email"
              className="block text-[13px] font-medium text-[#425466]"
            >
              Email
            </label>
            <input
              id="login-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@company.com"
              className="flat-input w-full h-10 px-3 rounded-lg"
            />
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label
                htmlFor="login-password"
                className="block text-[13px] font-medium text-[#425466]"
              >
                Password
              </label>
              <Link
                href="/auth/forgot-password/"
                className="text-xs text-[#0066CC] hover:underline"
              >
                Forgot your password?
              </Link>
            </div>
            <input
              id="login-password"
              type="password"
              required
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="flat-input w-full h-10 px-3 rounded-lg"
            />
          </div>

          <div className="space-y-2 pt-0.5 text-[12px] text-[#425466]">
            <label className="flex items-start gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={ageConfirmed}
                onChange={(e) => setAgeConfirmed(e.target.checked)}
                className="mt-0.5 h-3.5 w-3.5 rounded border-[#D2D6DC] accent-[#1D1D1F] shrink-0"
              />
              <span>I confirm I am 18 years of age or older.</span>
            </label>
            <label className="flex items-start gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={privacyAccepted}
                onChange={(e) => setPrivacyAccepted(e.target.checked)}
                className="mt-0.5 h-3.5 w-3.5 rounded border-[#D2D6DC] accent-[#1D1D1F] shrink-0"
              />
              <span>
                I have read and accept the{" "}
                <Link href="/privacy/" className="text-[#1D1D1F] underline">
                  Privacy Policy
                </Link>
                .
              </span>
            </label>
            <label className="flex items-start gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={termsAccepted}
                onChange={(e) => setTermsAccepted(e.target.checked)}
                className="mt-0.5 h-3.5 w-3.5 rounded border-[#D2D6DC] accent-[#1D1D1F] shrink-0"
              />
              <span>
                I have read and accept the{" "}
                <Link href="/terms/" className="text-[#1D1D1F] underline">
                  Terms &amp; Conditions
                </Link>
                .
              </span>
            </label>
          </div>

          <button
            type="submit"
            disabled={!allConsented || loading}
            className="btn-primary w-full h-10 rounded-lg text-[14px] inline-flex items-center justify-center gap-2 mt-1 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {loading && <Loader2 className="w-4 h-4 animate-spin" />}
            <span>Sign in</span>
          </button>

          <button
            type="button"
            disabled={!allConsented || loading}
            onClick={handleGoogleLogin}
            className="btn-outline w-full h-10 rounded-lg text-[13.5px] inline-flex items-center justify-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <span>Continue with Google</span>
          </button>
        </form>
      </div>
    </AuthFrame>
  );
}
