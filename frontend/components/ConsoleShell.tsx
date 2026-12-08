"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  Box,
  CreditCard,
  KeyRound,
  Loader2,
  LogOut,
  MessageSquare,
  Settings,
} from "lucide-react";
import ZeroGpuLogo from "./ZeroGpuLogo";
import {
  UserProfile,
  apiFetch,
  getJwtToken,
  logoutSession,
} from "./api";

export type ConsoleTab =
  | "models"
  | "playground"
  | "keys"
  | "billing"
  | "settings"
  | "admin";

interface ConsoleShellProps {
  activeTab?: ConsoleTab;
  requireAuth?: boolean;
  children: React.ReactNode;
  profile?: UserProfile | null;
  onProfileLoaded?: (profile: UserProfile) => void;
}

const TABS: {
  id: ConsoleTab;
  label: string;
  shortLabel: string;
  href: string;
  icon: React.ComponentType<{ className?: string }>;
}[] = [
  { id: "models", label: "Models", shortLabel: "Models", href: "/dashboard/", icon: Box },
  {
    id: "playground",
    label: "Playground",
    shortLabel: "Chat",
    href: "/playground/",
    icon: MessageSquare,
  },
  { id: "keys", label: "API keys", shortLabel: "Keys", href: "/keys/", icon: KeyRound },
  {
    id: "billing",
    label: "Billing",
    shortLabel: "Billing",
    href: "/billing/",
    icon: CreditCard,
  },
  {
    id: "settings",
    label: "Settings",
    shortLabel: "Settings",
    href: "/settings/",
    icon: Settings,
  },
];

export default function ConsoleShell({
  activeTab,
  requireAuth = true,
  children,
  profile: externalProfile,
  onProfileLoaded,
}: ConsoleShellProps) {
  const router = useRouter();
  const [profile, setProfile] = useState<UserProfile | null>(
    externalProfile || null
  );
  const [isLoggedIn, setIsLoggedIn] = useState(false);
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    const token = getJwtToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    fetch("/api/auth/me", {
      credentials: "same-origin",
      headers,
      cache: "no-store",
    })
      .then(async (res) => {
        if (!res.ok) {
          setIsLoggedIn(false);
          setChecked(true);
          if (requireAuth) {
            router.replace("/auth/login/");
          }
          return;
        }
        const data: UserProfile = await res.json();
        setIsLoggedIn(true);
        setChecked(true);
        setProfile(data);
        onProfileLoaded?.(data);
      })
      .catch(() => {
        setIsLoggedIn(false);
        setChecked(true);
        if (requireAuth) {
          router.replace("/auth/login/");
        }
      });
  }, [router, requireAuth, onProfileLoaded]);

  useEffect(() => {
    if (externalProfile) {
      setProfile(externalProfile);
    }
  }, [externalProfile]);

  const handleLogout = async () => {
    await logoutSession();
    router.push("/auth/login/");
  };

  if (requireAuth && (!checked || !isLoggedIn)) {
    return (
      <div className="min-h-screen bg-[#FFFFFF] flex items-center justify-center">
        <div className="flex items-center gap-2 text-sm text-[#6E6E73]">
          <Loader2 className="w-4 h-4 animate-spin text-[#1D1D1F]" />
          <span>Loading...</span>
        </div>
      </div>
    );
  }

  const activeProfile = externalProfile || profile;

  // Public Editorial Chrome (used on /privacy and /terms)
  if (!requireAuth && !isLoggedIn) {
    return (
      <div className="min-h-[100dvh] bg-[#FFFFFF] text-[#1D1D1F] flex flex-col overflow-x-hidden">
        <header className="sticky top-0 z-30 bg-[#FFFFFF] border-b border-[#E6E8EC]">
          <div className="max-w-[1040px] mx-auto px-4 sm:px-8 h-12 flex items-center justify-between gap-4">
            <Link href="/" className="shrink-0">
              <ZeroGpuLogo size="sm" />
            </Link>
            <div className="flex items-center gap-2.5">
              <Link
                href="/auth/login/"
                className="text-[13px] font-medium text-[#425466] hover:text-[#1D1D1F] px-2.5 py-1"
              >
                Sign in
              </Link>
              <Link
                href="/auth/signup/"
                className="btn-primary px-3 py-1.5 rounded-md text-xs"
              >
                Get started
              </Link>
            </div>
          </div>
        </header>

        <main className="flex-1 w-full max-w-[1040px] mx-auto px-4 sm:px-8 py-8 sm:py-12">
          {children}
        </main>

        <footer className="border-t border-[#E6E8EC] bg-[#FFFFFF]">
          <div className="max-w-[1040px] mx-auto px-4 sm:px-8 py-6 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3 text-xs text-[#6E6E73]">
            <span>© ZeroGPU</span>
            <div className="flex flex-wrap items-center gap-5">
              <Link href="/privacy/" className="hover:text-[#1D1D1F]">
                Privacy
              </Link>
              <Link href="/terms/" className="hover:text-[#1D1D1F]">
                Terms
              </Link>
              <a href="mailto:zerogpu@gmail.com" className="hover:text-[#1D1D1F]">
                zerogpu@gmail.com
              </a>
            </div>
          </div>
        </footer>
      </div>
    );
  }

  const credits = activeProfile?.compute_credits ?? 0;
  const maxCredits = activeProfile?.compute_credits_max ?? 25;
  const creditPct = Math.min(100, Math.max(0, (credits / Math.max(1, maxCredits)) * 100));

  // Authenticated Workspace — Stripe Left-Sidebar Rail + Clean Main Stage (Zero Admin Links)
  return (
    <div className="min-h-[100dvh] bg-[#FFFFFF] text-[#1D1D1F] flex flex-col md:flex-row overflow-x-hidden">
      {/* Desktop Fixed Left Sidebar */}
      <aside className="hidden md:flex md:w-[232px] md:shrink-0 md:flex-col md:justify-between bg-[#F7F8FA] border-r border-[#E6E8EC] md:sticky md:top-0 md:h-screen">
        <div className="p-4 space-y-6">
          <div className="px-2 pt-1">
            <Link href="/" className="inline-flex items-center">
              <ZeroGpuLogo size="sm" />
            </Link>
          </div>

          <nav aria-label="Workspace Navigation" className="space-y-0.5">
            {TABS.map((tab) => {
              const Icon = tab.icon;
              const isActive = activeTab === tab.id;
              return (
                <Link
                  key={tab.id}
                  href={tab.href}
                  className={`flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-[13.5px] font-medium border ${
                    isActive
                      ? "bg-[#FFFFFF] text-[#1D1D1F] border-[#E2E5E9] shadow-[0_1px_2px_rgba(0,0,0,0.04)]"
                      : "border-transparent text-[#425466] hover:text-[#1D1D1F] hover:bg-[#EFEFF2]/60"
                  }`}
                >
                  <Icon
                    className={`w-4 h-4 shrink-0 ${
                      isActive ? "text-[#1D1D1F]" : "text-[#6E6E73]"
                    }`}
                  />
                  <span>{tab.label}</span>
                </Link>
              );
            })}
          </nav>
        </div>

        {/* Bottom Workspace Account & Credits Block */}
        <div className="p-4 border-t border-[#E6E8EC] space-y-3">
          {activeProfile && (
            <Link
              href="/billing/"
              className="block rounded-lg bg-[#FFFFFF] border border-[#E6E8EC] p-3 hover:border-[#D2D6DC]"
            >
              <div className="flex items-center justify-between text-xs">
                <span className="text-[#6E6E73] font-medium">Credits</span>
                <span className="font-mono font-semibold text-[#1D1D1F] zg-tabular">
                  {credits} / {maxCredits}
                </span>
              </div>
              <div className="w-full h-1.5 rounded-full bg-[#EFEFF2] overflow-hidden mt-2">
                <div
                  style={{ width: `${creditPct}%` }}
                  className="h-full bg-[#1D1D1F] rounded-full"
                />
              </div>
            </Link>
          )}

          <div className="flex items-center justify-between gap-2 px-1">
            <span
              className="text-xs text-[#6E6E73] truncate"
              title={activeProfile?.email || ""}
            >
              {activeProfile?.email || "Signed in"}
            </span>
            <button
              type="button"
              onClick={handleLogout}
              title="Sign out"
              className="inline-flex items-center gap-1 text-xs font-medium text-[#425466] hover:text-[#1D1D1F] shrink-0"
            >
              <LogOut className="w-3.5 h-3.5" />
              <span>Sign out</span>
            </button>
          </div>
        </div>
      </aside>

      {/* Mobile Header + 5-Tab Strip */}
      <header className="md:hidden sticky top-0 z-30 bg-[#FFFFFF] border-b border-[#E6E8EC]">
        <div className="px-4 h-13 py-2.5 flex items-center justify-between gap-2">
          <Link href="/" className="shrink-0">
            <ZeroGpuLogo size="sm" />
          </Link>
          <div className="flex items-center gap-2 shrink-0">
            {activeProfile && (
              <Link
                href="/billing/"
                className="px-2 py-1 rounded-md bg-[#F5F5F7] border border-[#E6E8EC] font-mono text-[11px] text-[#1D1D1F] zg-tabular"
              >
                {credits}/{maxCredits}
              </Link>
            )}
            <button
              type="button"
              onClick={handleLogout}
              aria-label="Sign out"
              className="btn-outline p-1.5 rounded-md"
            >
              <LogOut className="w-3.5 h-3.5 text-[#425466]" />
            </button>
          </div>
        </div>

        <nav
          aria-label="Mobile Console Tabs"
          className="grid grid-cols-5 border-t border-[#E6E8EC] bg-[#F7F8FA]"
        >
          {TABS.map((tab) => {
            const Icon = tab.icon;
            const isActive = activeTab === tab.id;
            return (
              <Link
                key={tab.id}
                href={tab.href}
                className={`py-2 px-1 flex items-center justify-center gap-1 text-[11px] font-medium border-b-2 ${
                  isActive
                    ? "border-[#1D1D1F] text-[#1D1D1F] bg-[#FFFFFF]"
                    : "border-transparent text-[#6E6E73]"
                }`}
              >
                <Icon className="w-3.5 h-3.5 shrink-0" />
                <span className="truncate">{tab.shortLabel}</span>
              </Link>
            );
          })}
        </nav>
      </header>

      {/* Main Content Stage with Subtle Top Atmospheric Glass Aura */}
      <div className="relative flex-1 min-w-0 flex flex-col overflow-hidden">
        <div
          aria-hidden="true"
          className="pointer-events-none select-none absolute inset-x-0 top-0 h-56 z-0 overflow-hidden"
        >
          <img
            src="/images/hero-atmosphere.jpg"
            alt=""
            className="w-full h-full object-cover object-right-top opacity-45"
          />
          <div
            className="absolute inset-0"
            style={{
              background:
                "linear-gradient(to bottom, rgba(255,255,255,0.35) 0%, rgba(255,255,255,0.82) 65%, #FFFFFF 100%)",
            }}
          />
        </div>

        <main className="relative z-10 flex-1 w-full max-w-[980px] mx-auto px-4 sm:px-8 py-6 sm:py-9">
          {children}
        </main>

        <footer className="border-t border-[#E6E8EC] bg-[#FFFFFF]">
          <div className="max-w-[980px] mx-auto px-4 sm:px-8 py-4 flex flex-wrap items-center justify-between gap-2 text-xs text-[#6E6E73]">
            <span>© ZeroGPU</span>
            <div className="flex items-center gap-4">
              <Link href="/privacy/" className="hover:text-[#1D1D1F]">
                Privacy
              </Link>
              <Link href="/terms/" className="hover:text-[#1D1D1F]">
                Terms
              </Link>
              <a href="mailto:zerogpu@gmail.com" className="hover:text-[#1D1D1F]">
                Support
              </a>
            </div>
          </div>
        </footer>
      </div>
    </div>
  );
}
