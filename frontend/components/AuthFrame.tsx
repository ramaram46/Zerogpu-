"use client";

import React from "react";
import Link from "next/link";
import ZeroGpuLogo from "./ZeroGpuLogo";

interface AuthFrameProps {
  children: React.ReactNode;
  footerPrompt?: React.ReactNode;
}

export default function AuthFrame({ children, footerPrompt }: AuthFrameProps) {
  return (
    <div className="relative min-h-[100dvh] bg-[#F7F8FA] text-[#1D1D1F] flex flex-col overflow-hidden">
      {/* Architectural Glass & Titanium Backdrop */}
      <div
        aria-hidden="true"
        className="pointer-events-none select-none absolute inset-0 z-0"
      >
        <img
          src="/images/auth-atmosphere.jpg"
          alt=""
          className="w-full h-full object-cover object-center opacity-80"
        />
        <div
          className="absolute inset-0"
          style={{
            background:
              "radial-gradient(circle at 50% 48%, rgba(255,255,255,0.28) 0%, rgba(247,248,250,0.62) 100%)",
          }}
        />
      </div>

      <div className="relative z-10 flex-1 w-full max-w-[1040px] mx-auto px-4 sm:px-8 zg-grid-rails flex flex-col justify-between py-7 sm:py-10">
        {/* Top-left Brand Mark Only — Stripe Dashboard Auth Pattern */}
        <div>
          <Link href="/" className="inline-flex items-center">
            <ZeroGpuLogo size="md" />
          </Link>
        </div>

        {/* Centered Frosted Glass Auth Sheet */}
        <main className="w-full max-w-[420px] mx-auto my-8">
          <div className="zg-glass-sheet rounded-xl overflow-hidden">
            <div className="p-6 sm:p-8">{children}</div>
            {footerPrompt && (
              <div className="px-6 sm:px-8 py-4 bg-[#F7F8FA]/85 border-t border-[#E6E8EC] text-center text-[13px] text-[#6E6E73]">
                {footerPrompt}
              </div>
            )}
          </div>
        </main>

        {/* Quiet Legal Footer */}
        <footer className="flex flex-wrap items-center justify-between gap-3 text-xs text-[#6E6E73]">
          <span>© ZeroGPU</span>
          <div className="flex items-center gap-4">
            <Link href="/privacy/" className="hover:text-[#1D1D1F]">
              Privacy
            </Link>
            <Link href="/terms/" className="hover:text-[#1D1D1F]">
              Terms
            </Link>
            <a href="mailto:zerogpu@gmail.com" className="hover:text-[#1D1D1F]">
              Contact
            </a>
          </div>
        </footer>
      </div>
    </div>
  );
}
