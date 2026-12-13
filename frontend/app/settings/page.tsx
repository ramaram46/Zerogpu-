"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import ConsoleShell from "@/components/ConsoleShell";
import { UserProfile, apiFetch, clearAuthSession } from "@/components/api";
import { AlertCircle, Loader2 } from "lucide-react";

export default function SettingsPage() {
  const router = useRouter();
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleDeleteAccount = async () => {
    setError(null);
    setDeleting(true);
    try {
      await apiFetch("/api/auth/account", { method: "DELETE" });
      clearAuthSession();
      router.replace("/auth/login/?erased=1");
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Could not delete account."
      );
      setDeleting(false);
    }
  };

  return (
    <ConsoleShell
      activeTab="settings"
      profile={profile}
      onProfileLoaded={setProfile}
    >
      <div className="max-w-2xl space-y-8">
        <div className="pb-5 border-b border-[#E6E8EC]">
          <h1 className="text-[24px] font-semibold tracking-[-0.024em] text-[#1D1D1F]">
            Settings
          </h1>
          <p className="text-[13.5px] text-[#6E6E73] mt-1">
            Manage your workspace profile, artifact retention, and account access.
          </p>
        </div>

        {error && (
          <div
            role="alert"
            className="p-3.5 rounded-lg bg-[#FFF5F5] border border-[#FFC9C9] text-xs text-[#C92A2A] flex items-start gap-2"
          >
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{error}</span>
          </div>
        )}

        {/* Workspace Profile */}
        <section className="zg-card rounded-xl divide-y divide-[#EDF0F4] text-[13.5px]">
          <div className="p-4 sm:p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-1">
            <span className="text-[#6E6E73]">Name</span>
            <span className="font-medium text-[#1D1D1F]">
              {profile?.full_name || "—"}
            </span>
          </div>
          <div className="p-4 sm:p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-1">
            <span className="text-[#6E6E73]">Email</span>
            <span className="font-mono text-xs text-[#1D1D1F] break-all">
              {profile?.email || "—"}
            </span>
          </div>
          <div className="p-4 sm:p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-1">
            <span className="text-[#6E6E73]">Artifact retention</span>
            <span className="text-[#1D1D1F]">
              Idle GGUF files auto-clear after 7 days
            </span>
          </div>
          <div className="p-4 sm:p-5 flex flex-wrap items-center justify-between gap-3 text-xs text-[#6E6E73]">
            <div className="flex items-center gap-4">
              <Link href="/help/" className="text-[#0066CC] hover:underline">
                Help
              </Link>
              <Link href="/privacy/" className="text-[#0066CC] hover:underline">
                Privacy Policy
              </Link>
              <Link href="/terms/" className="text-[#0066CC] hover:underline">
                Terms of Service
              </Link>
            </div>
            <a
              href="mailto:zerogpu@gmail.com"
              className="font-mono hover:text-[#1D1D1F]"
            >
              zerogpu@gmail.com
            </a>
          </div>
        </section>

        {/* Delete Account */}
        <section className="zg-card rounded-xl p-5 sm:p-6 space-y-4">
          <div className="space-y-1">
            <h2 className="text-[15px] font-semibold text-[#1D1D1F]">
              Delete account
            </h2>
            <p className="text-[13px] text-[#6E6E73] leading-relaxed">
              Permanently remove your account, API keys, converted GGUF models,
              and usage history. This action cannot be undone.
            </p>
          </div>

          {!confirmOpen ? (
            <button
              type="button"
              onClick={() => setConfirmOpen(true)}
              className="btn-outline px-3.5 py-2 rounded-lg text-xs text-[#C92A2A]"
            >
              Delete account...
            </button>
          ) : (
            <div className="p-4 rounded-lg bg-[#FFF5F5] border border-[#FFC9C9] flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <span className="text-xs text-[#C92A2A] font-medium">
                Confirm permanent deletion of {profile?.email || "this account"}?
              </span>
              <div className="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  disabled={deleting}
                  onClick={() => setConfirmOpen(false)}
                  className="btn-outline px-3 py-1.5 rounded-md text-xs"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={deleting}
                  onClick={handleDeleteAccount}
                  className="btn-danger inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-md text-xs"
                >
                  {deleting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                  <span>{deleting ? "Deleting..." : "Delete permanently"}</span>
                </button>
              </div>
            </div>
          )}
        </section>
      </div>
    </ConsoleShell>
  );
}
