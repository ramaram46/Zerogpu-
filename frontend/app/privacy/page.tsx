"use client";

import React from "react";
import Link from "next/link";
import ConsoleShell from "@/components/ConsoleShell";

export default function PrivacyPage() {
  return (
    <ConsoleShell requireAuth={false}>
      <article className="max-w-2xl space-y-8 py-2">
        <header className="space-y-2 pb-6 border-b border-[#E6E8EC]">
          <div className="text-xs font-medium text-[#6E6E73]">Legal</div>
          <h1 className="text-[28px] sm:text-[34px] font-semibold tracking-[-0.028em] text-[#1D1D1F]">
            Privacy Policy
          </h1>
          <p className="text-[13.5px] text-[#6E6E73]">
            How ZeroGPU handles account credentials, model weights, and inference requests.
          </p>
        </header>

        <section className="space-y-6 text-[14.5px] text-[#425466] leading-relaxed">
          <div className="space-y-2">
            <h2 className="text-[16px] font-semibold text-[#1D1D1F]">
              1. Information we collect
            </h2>
            <p>
              When you create a workspace, we store your name, email address, a
              salted password hash, and SHA-256 digests of your API keys. Plaintext
              API keys and passwords are never written to our database.
            </p>
          </div>

          <div className="space-y-2">
            <h2 className="text-[16px] font-semibold text-[#1D1D1F]">
              2. Model tokens &amp; converted weights
            </h2>
            <p>
              Optional Hugging Face tokens provided for gated repositories or Hub
              uploads are held strictly in process memory for the duration of that
              transfer and are discarded immediately afterward. Converted{" "}
              <code className="font-mono text-xs text-[#1D1D1F]">.gguf</code>{" "}
              artifacts that remain unused for 7 days are automatically purged from
              local storage.
            </p>
          </div>

          <div className="space-y-2">
            <h2 className="text-[16px] font-semibold text-[#1D1D1F]">
              3. Inference logs &amp; security
            </h2>
            <p>
              We record token counts and request latency so you can monitor usage
              in your billing ledger. Prompt payloads are streamed directly to the
              CPU inference worker and are not sold or used to train models.
            </p>
          </div>

          <div className="space-y-2">
            <h2 className="text-[16px] font-semibold text-[#1D1D1F]">
              4. Account deletion &amp; contact
            </h2>
            <p>
              ZeroGPU is intended for individuals aged 18 and older. You can
              permanently delete your account, API keys, converted models, and
              usage logs at any time from{" "}
              <Link href="/settings/" className="text-[#0066CC] hover:underline">
                Settings
              </Link>
              , or by contacting{" "}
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
