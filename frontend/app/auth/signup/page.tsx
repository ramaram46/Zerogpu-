"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import AuthFrame from "@/components/AuthFrame";
import { saveAuthSession } from "@/components/api";
import { fetchAndSolvePow } from "@/components/pow";
import { ArrowRight, Check, Copy, Loader2 } from "lucide-react";

export default function SignupPage() {
  const router = useRouter();
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [ageConfirmed, setAgeConfirmed] = useState(false);
  const [privacyAccepted, setPrivacyAccepted] = useState(false);
  const [termsAccepted, setTermsAccepted] = useState(false);
  const [googleOAuthEnabled, setGoogleOAuthEnabled] = useState<boolean | null>(
    null
  );
  const [googleNotice, setGoogleNotice] = useState<string | null>(null);
  const [regMode, setRegMode] = useState<
    "pro_trial_open" | "approval_required" | "invite_only"
  >("pro_trial_open");

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [issuedKey, setIssuedKey] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const allConsented = ageConfirmed && privacyAccepted && termsAccepted;

  useEffect(() => {
    fetch("/api/auth/challenge", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d?.registration_mode) {
          setRegMode(d.registration_mode);
        }
        if (typeof d?.google_oauth_enabled === "boolean") {
          setGoogleOAuthEnabled(d.google_oauth_enabled);
        }
      })
      .catch(() => {});
  }, []);

  const handleGoogleSignup = () => {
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

    const cleanEmail = email.trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail)) {
      setError("Enter a valid email address.");
      return;
    }
    if (password.length < 8) {
      setError("Password must be at least 8 characters.");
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
      const pow = await fetchAndSolvePow();

      if (regMode === "pro_trial_open" && fullName.trim().length >= 2) {
        const res = await fetch("/api/billing/activate-trial", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            full_name: fullName.trim(),
            email: cleanEmail,
            password,
            age_confirmed: ageConfirmed,
            privacy_accepted: privacyAccepted,
            terms_accepted: termsAccepted,
            pow_challenge: pow.challenge,
            pow_nonce: pow.nonce,
          }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(
            typeof data?.detail === "string"
              ? data.detail
              : "Could not create account."
          );
        }
        saveAuthSession(data.access_token, data.api_key, data.email);
        if (data.api_key) {
          setIssuedKey(data.api_key);
        } else {
          router.push("/dashboard/");
        }
        return;
      }

      const res = await fetch("/api/auth/signup", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          full_name: fullName.trim() || undefined,
          email: cleanEmail,
          password,
          invite_code: inviteCode.trim() || undefined,
          age_confirmed: ageConfirmed,
          privacy_accepted: privacyAccepted,
          terms_accepted: termsAccepted,
          pow_challenge: pow.challenge,
          pow_nonce: pow.nonce,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : "Could not create account."
        );
      }

      saveAuthSession(data.access_token, data.api_key, data.email);
      if (data.api_key) {
        setIssuedKey(data.api_key);
      } else {
        router.push("/dashboard/");
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Registration failed.");
    } finally {
      setLoading(false);
    }
  };

  const copyKey = async () => {
    if (!issuedKey) return;
    await navigator.clipboard.writeText(issuedKey);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  if (issuedKey) {
    return (
      <AuthFrame>
        <div className="space-y-4">
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-[#1D1D1F]">
            Save your secret API key
          </h1>
          <p className="text-[13px] text-[#6E6E73] leading-relaxed">
            This secret key is shown once and stored as a SHA-256 hash. Copy it
            now before opening your console.
          </p>

          <div className="p-3 rounded-lg bg-[#F5F5F7] border border-[#E6E8EC] flex items-center justify-between gap-2">
            <code className="font-mono text-xs text-[#1D1D1F] break-all">
              {issuedKey}
            </code>
            <button
              type="button"
              onClick={copyKey}
              className="btn-outline px-2.5 py-1.5 rounded-md text-xs inline-flex items-center gap-1 shrink-0"
            >
              {copied ? (
                <>
                  <Check className="w-3.5 h-3.5 text-[#0E7A4E]" />
                  <span>Copied</span>
                </>
              ) : (
                <>
                  <Copy className="w-3.5 h-3.5" />
                  <span>Copy</span>
                </>
              )}
            </button>
          </div>

          <button
            type="button"
            onClick={() => router.push("/dashboard/")}
            className="btn-primary w-full h-10 rounded-lg text-[14px] inline-flex items-center justify-center gap-2"
          >
            <span>Continue to console</span>
            <ArrowRight className="w-4 h-4" />
          </button>
        </div>
      </AuthFrame>
    );
  }

  return (
    <AuthFrame
      footerPrompt={
        <>
          Already have an account?{" "}
          <Link
            href="/auth/login/"
            className="font-medium text-[#0066CC] hover:underline"
          >
            Sign in
          </Link>
        </>
      }
    >
      <div className="space-y-5">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-[#1D1D1F]">
            Create your ZeroGPU account
          </h1>
          <p className="text-[13px] text-[#6E6E73] mt-1">
            Includes 25 free compute credits. No credit card required.
          </p>
        </div>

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
              htmlFor="signup-name"
              className="block text-[13px] font-medium text-[#425466]"
            >
              Full name
            </label>
            <input
              id="signup-name"
              type="text"
              required
              autoComplete="name"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder="Ada Lovelace"
              className="flat-input w-full h-10 px-3 rounded-lg"
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="signup-email"
              className="block text-[13px] font-medium text-[#425466]"
            >
              Email
            </label>
            <input
              id="signup-email"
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
            <label
              htmlFor="signup-password"
              className="block text-[13px] font-medium text-[#425466]"
            >
              Password
            </label>
            <input
              id="signup-password"
              type="password"
              required
              minLength={8}
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="At least 8 characters"
              className="flat-input w-full h-10 px-3 rounded-lg"
            />
          </div>

          {regMode === "invite_only" && (
            <div className="space-y-1.5">
              <label
                htmlFor="signup-invite"
                className="block text-[13px] font-medium text-[#425466]"
              >
                Invite code
              </label>
              <input
                id="signup-invite"
                type="text"
                required
                value={inviteCode}
                onChange={(e) => setInviteCode(e.target.value)}
                placeholder="ZG-XXXXXX"
                className="flat-input w-full h-10 px-3 rounded-lg font-mono uppercase"
              />
            </div>
          )}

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
            <span>{loading ? "Creating account..." : "Create account"}</span>
          </button>

          <button
            type="button"
            disabled={!allConsented || loading}
            onClick={handleGoogleSignup}
            className="btn-outline w-full h-10 rounded-lg text-[13.5px] inline-flex items-center justify-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <span>Continue with Google</span>
          </button>
        </form>
      </div>
    </AuthFrame>
  );
}
