"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Loader2, X } from "lucide-react";
import ZeroGpuLogo from "./ZeroGpuLogo";
import {
  UserProfile,
  getJwtToken,
  saveAuthSession,
  saveTrialToast,
} from "./api";
import { fetchAndSolvePow } from "./pow";

interface ProTrialModalProps {
  open: boolean;
  onClose: () => void;
  existingProfile?: UserProfile | null;
  onActivated?: () => void;
}

export default function ProTrialModal({
  open,
  onClose,
  existingProfile,
  onActivated,
}: ProTrialModalProps) {
  const router = useRouter();
  const isLoggedIn = Boolean(existingProfile || getJwtToken());

  const [fullName, setFullName] = useState(existingProfile?.full_name || "");
  const [email, setEmail] = useState(existingProfile?.email || "");
  const [password, setPassword] = useState("");
  const [buildUseCase, setBuildUseCase] = useState("");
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
  >(existingProfile?.registration_mode || "pro_trial_open");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const allConsented = ageConfirmed && privacyAccepted && termsAccepted;

  useEffect(() => {
    if (!open) return;
    setError(null);
    setGoogleNotice(null);
    setAgeConfirmed(false);
    setPrivacyAccepted(false);
    setTermsAccepted(false);
    if (existingProfile?.email) setEmail(existingProfile.email);
    if (existingProfile?.full_name) setFullName(existingProfile.full_name);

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
  }, [open, existingProfile]);

  if (!open) return null;

  const handleGoogleContinue = () => {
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

    const cleanName = fullName.trim();
    const cleanEmail = email.trim().toLowerCase();
    if (cleanName.length < 2) {
      setError("Enter your name.");
      return;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail)) {
      setError("Enter a valid email address.");
      return;
    }
    if (!isLoggedIn && password.length < 8) {
      setError("Password must be at least 8 characters.");
      return;
    }
    if (!allConsented) {
      setError(
        "Please confirm you are 18+ and accept both the Privacy Policy and Terms & Conditions."
      );
      return;
    }

    setSubmitting(true);
    try {
      const pow = await fetchAndSolvePow();
      const token = getJwtToken();
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
      };
      if (token) {
        headers["Authorization"] = `Bearer ${token}`;
      }

      const bodyPayload: Record<string, string | boolean> = {
        full_name: cleanName,
        email: cleanEmail,
        age_confirmed: ageConfirmed,
        privacy_accepted: privacyAccepted,
        terms_accepted: termsAccepted,
        pow_challenge: pow.challenge,
        pow_nonce: pow.nonce,
      };
      if (buildUseCase.trim()) {
        bodyPayload.build_use_case = buildUseCase.trim();
      }
      if (!isLoggedIn) {
        bodyPayload.password = password;
      }
      if (regMode === "invite_only" && inviteCode.trim()) {
        bodyPayload.invite_code = inviteCode.trim();
      }

      const res = await fetch("/api/billing/activate-trial", {
        method: "POST",
        credentials: "same-origin",
        headers,
        body: JSON.stringify(bodyPayload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const msg =
          typeof data?.detail === "string"
            ? data.detail
            : Array.isArray(data?.detail)
            ? data.detail[0]?.msg
            : "Could not activate workspace.";
        throw new Error(msg);
      }

      saveAuthSession(data.access_token, data.api_key, data.email);
      if (data.status === "pending_approval") {
        saveTrialToast("Account created. Your workspace is queued for review.");
      } else {
        saveTrialToast("Early Access activated — 25 compute credits added.");
      }
      onActivated?.();
      onClose();
      router.push("/dashboard/");
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Activation failed. Try again."
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="pro-trial-modal-title"
      className="fixed inset-0 z-50 bg-[#1D1D1F]/35 backdrop-blur-sm flex items-center justify-center p-4 overflow-y-auto"
    >
      <div className="w-full max-w-[420px] zg-glass-sheet !bg-[#FFFFFF]/[0.97] rounded-xl overflow-hidden my-auto">
        <div className="px-6 py-4 border-b border-[#E6E8EC] flex items-center justify-between">
          <ZeroGpuLogo size="sm" />
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="p-1 rounded-md text-[#6E6E73] hover:text-[#1D1D1F] hover:bg-[#F5F5F7]"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-6 space-y-3.5">
          <div className="flex items-baseline justify-between gap-3 pb-3 border-b border-[#E6E8EC]">
            <div>
              <h2
                id="pro-trial-modal-title"
                className="text-[17px] font-semibold tracking-[-0.015em] text-[#1D1D1F]"
              >
                Early Access Pro
              </h2>
              <p className="text-xs text-[#6E6E73] mt-0.5">
                25 compute credits · 100k tokens · No card required
              </p>
            </div>
            <div className="text-right shrink-0">
              <span className="font-mono text-lg font-semibold text-[#1D1D1F] zg-tabular">
                $0
              </span>
              <div className="text-[11px] text-[#6E6E73]">first month</div>
            </div>
          </div>

          {error && (
            <div
              role="alert"
              className="px-3 py-2.5 rounded-lg bg-[#FFF5F5] border border-[#FFC9C9] text-xs text-[#C92A2A]"
            >
              {error}
            </div>
          )}

          {googleNotice && (
            <div
              role="status"
              className="px-3 py-2.5 rounded-lg bg-[#F5F5F7] border border-[#E6E8EC] text-xs text-[#425466]"
            >
              {googleNotice}
            </div>
          )}

          <div className="space-y-1">
            <label
              htmlFor="trial-name"
              className="block text-[13px] font-medium text-[#1D1D1F]"
            >
              Full name
            </label>
            <input
              id="trial-name"
              type="text"
              required
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder="Ada Lovelace"
              className="flat-input w-full h-10 px-3 rounded-lg"
            />
          </div>

          <div className="space-y-1">
            <label
              htmlFor="trial-email"
              className="block text-[13px] font-medium text-[#1D1D1F]"
            >
              Email
            </label>
            <input
              id="trial-email"
              type="email"
              required
              disabled={isLoggedIn && Boolean(existingProfile?.email)}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@company.com"
              className="flat-input w-full h-10 px-3 rounded-lg disabled:bg-[#F5F5F7] disabled:text-[#6E6E73]"
            />
          </div>

          {!isLoggedIn && (
            <div className="space-y-1">
              <label
                htmlFor="trial-password"
                className="block text-[13px] font-medium text-[#1D1D1F]"
              >
                Password
              </label>
              <input
                id="trial-password"
                type="password"
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="At least 8 characters"
                className="flat-input w-full h-10 px-3 rounded-lg"
              />
            </div>
          )}

          <div className="space-y-1">
            <label
              htmlFor="trial-use-case"
              className="block text-[13px] font-medium text-[#1D1D1F]"
            >
              What are you building?{" "}
              <span className="text-[#6E6E73] font-normal">(optional)</span>
            </label>
            <input
              id="trial-use-case"
              type="text"
              maxLength={300}
              value={buildUseCase}
              onChange={(e) => setBuildUseCase(e.target.value)}
              placeholder="Local agents, RAG, coding assistant..."
              className="flat-input w-full h-10 px-3 rounded-lg"
            />
          </div>

          {regMode === "invite_only" && (
            <div className="space-y-1">
              <label
                htmlFor="trial-invite"
                className="block text-[13px] font-medium text-[#1D1D1F]"
              >
                Invite code
              </label>
              <input
                id="trial-invite"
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
                <Link
                  href="/privacy/"
                  onClick={onClose}
                  className="text-[#1D1D1F] underline"
                >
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
                <Link
                  href="/terms/"
                  onClick={onClose}
                  className="text-[#1D1D1F] underline"
                >
                  Terms &amp; Conditions
                </Link>
                .
              </span>
            </label>
          </div>

          <button
            type="submit"
            disabled={!allConsented || submitting}
            className="btn-primary w-full h-10 rounded-lg text-[14px] inline-flex items-center justify-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {submitting && <Loader2 className="w-4 h-4 animate-spin" />}
            <span>{submitting ? "Activating..." : "Activate free workspace"}</span>
          </button>

          {!isLoggedIn && (
            <button
              type="button"
              disabled={!allConsented || submitting}
              onClick={handleGoogleContinue}
              className="btn-outline w-full h-10 rounded-lg text-[13.5px] inline-flex items-center justify-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <span>Continue with Google</span>
            </button>
          )}
        </form>
      </div>
    </div>
  );
}
