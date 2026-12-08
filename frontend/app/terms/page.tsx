"use client";

import React from "react";
import Link from "next/link";
import ConsoleShell from "@/components/ConsoleShell";

export default function TermsPage() {
  return (
    <ConsoleShell requireAuth={false}>
      <article className="max-w-2xl space-y-8 py-2">
        <header className="space-y-2 pb-6 border-b border-[#E6E8EC]">
          <div className="text-xs font-medium text-[#6E6E73]">Legal</div>
          <h1 className="text-[28px] sm:text-[34px] font-semibold tracking-[-0.028em] text-[#1D1D1F]">
            Terms of Service
          </h1>
          <p className="text-[13.5px] text-[#6E6E73]">
            Workspace terms governing model conversion, API access, and acceptable use.
          </p>
        </header>

        <section className="space-y-6 text-[14.5px] text-[#425466] leading-relaxed">
          <div className="space-y-2">
            <h2 className="text-[16px] font-semibold text-[#1D1D1F]">
              1. Eligibility &amp; account security
            </h2>
            <p>
              You must be at least 18 years old to create a ZeroGPU account. You
              are responsible for safeguarding your workspace password and{" "}
              <code className="font-mono text-xs text-[#1D1D1F]">zg_live_</code>{" "}
              API keys, and for revoking keys promptly if compromised.
            </p>
          </div>

          <div className="space-y-2">
            <h2 className="text-[16px] font-semibold text-[#1D1D1F]">
              2. Model licenses &amp; acceptable use
            </h2>
            <p>
              When converting or serving weights from Hugging Face, you agree to
              comply with the upstream license of each checkpoint. Automated abuse,
              multi-account credit farming, and unlawful workloads are prohibited.
            </p>
          </div>

          <div className="space-y-2">
            <h2 className="text-[16px] font-semibold text-[#1D1D1F]">
              3. Quotas, rate limits &amp; storage
            </h2>
            <p>
              Early Access accounts receive 25 starter compute credits at $0 with
              no payment method required. To keep shared CPU hosts responsive,
              inference requests are rate-limited per user and unused{" "}
              <code className="font-mono text-xs text-[#1D1D1F]">.gguf</code>{" "}
              files are removed after 7 days.
            </p>
          </div>

          <div className="space-y-2">
            <h2 className="text-[16px] font-semibold text-[#1D1D1F]">
              4. Termination
            </h2>
            <p>
              You may close and erase your workspace at any time from{" "}
              <Link href="/settings/" className="text-[#0066CC] hover:underline">
                Settings
              </Link>
              . Questions regarding these terms can be sent to{" "}
              <a
                href="mailto:zerogpu@gmail.com"
                className="text-[#0066CC] hover:underline font-mono text-[13px]"
              >
                zerogpu@gmail.com
              </a>
              .
            </p>
          </div>
        </section>
      </article>
    </ConsoleShell>
  );
}
