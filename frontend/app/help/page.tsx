"use client";

import React from "react";
import Link from "next/link";
import ConsoleShell from "@/components/ConsoleShell";

export default function HelpPage() {
  return (
    <ConsoleShell requireAuth={false}>
      <article className="max-w-2xl space-y-8 py-2">
        <header className="space-y-2 pb-6 border-b border-[#E6E8EC]">
          <div className="text-xs font-medium text-[#6E6E73]">Support</div>
          <h1 className="text-[28px] sm:text-[34px] font-semibold tracking-[-0.028em] text-[#09090B]">
            Help &amp; Documentation
          </h1>
          <p className="text-[13.5px] text-[#6E6E73]">
            Pure-CPU GGUF model compression, OpenAI API integration, and workspace support.
          </p>
        </header>

        <section className="space-y-6 text-[14.5px] text-[#425466] leading-relaxed">
          <div className="space-y-2">
            <h2 className="text-[16px] font-semibold text-[#09090B]">
              1. Compressing a Hugging Face checkpoint
            </h2>
            <p>
              Open{" "}
              <Link href="/dashboard/" className="text-[#0066CC] hover:underline">
                Models
              </Link>
              , enter any Hugging Face repository ID (<code className="font-mono text-xs text-[#09090B]">org/model-name</code>),
              and select <code className="font-mono text-xs text-[#09090B]">IQ2_XS</code>,{" "}
              <code className="font-mono text-xs text-[#09090B]">IQ3_XXS</code>,{" "}
              <code className="font-mono text-xs text-[#09090B]">IQ1_S</code>, or{" "}
              <code className="font-mono text-xs text-[#09090B]">Q4_K_M</code>. Every job runs importance-matrix calibration (<code className="font-mono text-xs text-[#09090B]">llama-imatrix</code>) and protects input/output head tensors on CPU.
            </p>
          </div>

          <div className="space-y-2">
            <h2 className="text-[16px] font-semibold text-[#09090B]">
              2. Calling the OpenAI-compatible API
            </h2>
            <p>
              Generate a bearer key in{" "}
              <Link href="/keys/" className="text-[#0066CC] hover:underline">
                API keys
              </Link>{" "}
              and point any OpenAI SDK client to{" "}
              <code className="font-mono text-xs text-[#09090B]">/v1/chat/completions</code>{" "}
              or <code className="font-mono text-xs text-[#09090B]">/v1/models</code>.
            </p>
          </div>

          <div className="space-y-2">
            <h2 className="text-[16px] font-semibold text-[#09090B]">
              3. Official contact &amp; credit requests
            </h2>
            <p>
              For technical assistance, quota increases, or privacy inquiries, email{" "}
              <a
                href="mailto:zerogpu@gmail.com"
                className="text-[#0066CC] hover:underline font-mono text-[13px]"
              >
                zerogpu@gmail.com
              </a>
              . Review our{" "}
              <Link href="/privacy/" className="text-[#0066CC] hover:underline">
                Privacy Policy
              </Link>{" "}
              and{" "}
              <Link href="/terms/" className="text-[#0066CC] hover:underline">
                Terms &amp; Conditions
              </Link>{" "}
              at any time.
            </p>
          </div>
        </section>
      </article>
    </ConsoleShell>
  );
}
