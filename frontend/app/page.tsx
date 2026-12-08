"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, Check, Copy } from "lucide-react";
import ProTrialModal from "@/components/ProTrialModal";
import ZeroGpuLogo from "@/components/ZeroGpuLogo";
import {
  CpuProfile,
  SwarmSummary,
  UserProfile,
  apiFetch,
  getJwtToken,
} from "@/components/api";

interface LiveRun {
  model: string;
  preset: string;
  original_mb?: number | null;
  compressed_mb?: number | null;
  tokens_per_sec?: number | null;
}

interface HealthSummary {
  status: string;
  cpu_profile?: CpuProfile;
  cpu_swarm?: SwarmSummary;
}

const QUANT_SPECS = {
  Q4_K_M: {
    title: "Q4_K_M · 4-bit K-quant",
    bpw: "4.85 bpw",
    reduction: "70% smaller",
    barPct: 30.3,
    note: "Recommended production balance for instruction-tuned checkpoints on AVX2, AVX-512, and ARM NEON.",
  },
  IQ2_XXS: {
    title: "IQ2_XXS · 2.06-bit calibrated",
    bpw: "2.06 bpw",
    reduction: "87% smaller",
    barPct: 12.9,
    note: "Importance-matrix vector quantization for running larger models inside tight CPU memory budgets.",
  },
  IQ1_S: {
    title: "IQ1_S · 1.56-bit ultra-compact",
    bpw: "1.56 bpw",
    reduction: "90% smaller",
    barPct: 9.8,
    note: "Extreme sub-2-bit compression designed for multi-node CPU RAM pooling over TCP RPC.",
  },
} as const;

export default function LandingPage() {
  const [loggedIn, setLoggedIn] = useState(false);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [proModalOpen, setProModalOpen] = useState(false);
  const [benchmarks, setBenchmarks] = useState<LiveRun[]>([]);
  const [health, setHealth] = useState<HealthSummary | null>(null);
  const [sdkTab, setSdkTab] = useState<"python" | "node" | "curl">("python");
  const [selectedSpec, setSelectedSpec] = useState<
    "Q4_K_M" | "IQ2_XXS" | "IQ1_S"
  >("Q4_K_M");
  const [copiedCode, setCopiedCode] = useState(false);
  const [origin, setOrigin] = useState("https://api.zerogpu.dev");

  useEffect(() => {
    const token = getJwtToken();
    setLoggedIn(Boolean(token));
    if (token) {
      apiFetch<UserProfile>("/api/auth/me")
        .then(setProfile)
        .catch(() => {});
    }
    if (typeof window !== "undefined") {
      setOrigin(window.location.origin);
    }

    fetch("/api/benchmarks/live")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d?.live_runs && Array.isArray(d.live_runs)) {
          setBenchmarks(d.live_runs.slice(0, 3));
        }
      })
      .catch(() => {});

    fetch("/api/health")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d?.status) setHealth(d);
      })
      .catch(() => {});
  }, []);

  const sampleModel =
    benchmarks[0]?.model && benchmarks[0]?.preset
      ? `${benchmarks[0].model}:${benchmarks[0].preset}`
      : "Qwen/Qwen2.5-0.5B-Instruct:Q4_K_M";

  const codeSnippets: Record<"python" | "node" | "curl", string> = {
    python: `from openai import OpenAI

client = OpenAI(
    base_url="${origin}/v1",
    api_key="zg_live_...",
)

stream = client.chat.completions.create(
    model="${sampleModel}",
    messages=[{"role": "user", "content": "Write a concise summary of memory-mapped inference."}],
    stream=True,
)
for chunk in stream:
    print(chunk.choices[0].delta.content or "", end="")`,
    node: `import OpenAI from "openai";

const client = new OpenAI({
  baseURL: "${origin}/v1",
  apiKey: process.env.ZEROGPU_API_KEY,
});

const res = await client.chat.completions.create({
  model: "${sampleModel}",
  messages: [{ role: "user", content: "Explain quantized dot products in plain English." }],
});
console.log(res.choices[0].message.content);`,
    curl: `curl -N "${origin}/v1/chat/completions" \\
  -H "Authorization: Bearer zg_live_..." \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "${sampleModel}",
    "messages": [{"role": "user", "content": "Hello from pure CPU."}],
    "stream": true
  }'`,
  };

  const copySnippet = async () => {
    await navigator.clipboard.writeText(codeSnippets[sdkTab]);
    setCopiedCode(true);
    setTimeout(() => setCopiedCode(false), 1800);
  };

  const spec = QUANT_SPECS[selectedSpec];
  const cpu = health?.cpu_profile;
  const swarm = health?.cpu_swarm;
  const topSpeed = benchmarks.find((b) => b.tokens_per_sec)?.tokens_per_sec;

  return (
    <div className="min-h-screen bg-[#FFFFFF] text-[#1D1D1F] flex flex-col overflow-x-hidden">
      {/* Compact 48px Global Navigation (Apple Frosted Glass + Stripe Restraint) */}
      <header className="sticky top-0 z-30 zg-frosted-nav border-b border-[#EAECEF]/85">
        <div className="max-w-[1080px] mx-auto px-4 sm:px-8 h-12 flex items-center justify-between gap-4">
          <div className="flex items-center gap-8 min-w-0">
            <Link href="/" className="shrink-0">
              <ZeroGpuLogo size="sm" />
            </Link>
            <nav className="hidden md:flex items-center gap-6 text-[13px] text-[#425466]">
              <a href="#platform" className="hover:text-[#1D1D1F]">
                Platform
              </a>
              <a href="#architecture" className="hover:text-[#1D1D1F]">
                Architecture
              </a>
              <a href="#pricing" className="hover:text-[#1D1D1F]">
                Pricing
              </a>
            </nav>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            {loggedIn ? (
              <Link
                href="/dashboard/"
                className="btn-primary inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-md text-xs"
              >
                <span>Console</span>
                <ArrowRight className="w-3.5 h-3.5" />
              </Link>
            ) : (
              <>
                <Link
                  href="/auth/login/"
                  className="text-[13px] font-medium text-[#425466] hover:text-[#1D1D1F] px-2.5 py-1"
                >
                  Sign in
                </Link>
                <button
                  type="button"
                  onClick={() => setProModalOpen(true)}
                  className="btn-primary px-3.5 py-1.5 rounded-md text-xs"
                >
                  Get started
                </button>
              </>
            )}
          </div>
        </div>
      </header>

      <main className="flex-1">
        {/* Hero Band — Architectural Titanium & Glass Backdrop + Stripe 1px Blueprint Rails */}
        <section className="relative overflow-hidden border-b border-[#EAECEF]">
          {/* Atmospheric Background Image Layer */}
          <div
            aria-hidden="true"
            className="pointer-events-none select-none absolute inset-0 z-0"
          >
            <img
              src="/images/hero-atmosphere.jpg"
              alt=""
              className="w-full h-full object-cover object-right-top opacity-95"
            />
            <div
              className="absolute inset-0"
              style={{
                background:
                  "linear-gradient(102deg, rgba(255,255,255,0.92) 0%, rgba(255,255,255,0.78) 44%, rgba(255,255,255,0.14) 100%)",
              }}
            />
            <div
              className="absolute inset-x-0 bottom-0 h-24"
              style={{
                background:
                  "linear-gradient(to top, #FFFFFF 0%, rgba(255,255,255,0) 100%)",
              }}
            />
          </div>

          <div className="relative z-10 max-w-[1080px] mx-auto px-4 sm:px-8 pt-14 pb-16 sm:pt-20 sm:pb-20 zg-grid-rails">
            <div className="max-w-[780px] space-y-6">
              {/* Quiet Live Telemetry Line (Zero Pill Clutter) */}
              <div className="text-[13px] text-[#6E6E73] zg-tabular flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="font-medium text-[#1D1D1F]">Host runtime:</span>
                <span className="font-mono text-xs">
                  {cpu?.kernels && cpu.kernels.length > 0
                    ? cpu.kernels.slice(0, 3).join(" · ")
                    : "OpenBLAS · SIMD"}
                  {swarm && swarm.online_nodes > 0
                    ? ` · ${swarm.online_nodes} RPC node (${(
                        swarm.free_ram_mb / 1024
                      ).toFixed(1)} GB)`
                    : ""}
                  {topSpeed ? ` · ${topSpeed.toFixed(1)} tok/s` : ""}
                </span>
              </div>

              {/* Stripe Two-Tone Editorial Headline */}
              <h1 className="text-[34px] sm:text-[48px] font-semibold tracking-[-0.03em] leading-[1.12] text-[#1D1D1F]">
                Run open-weight models on pure CPU.{" "}
                <span className="font-normal text-[#6E6E73]">
                  Convert Hugging Face checkpoints to compact GGUF weights and
                  serve an OpenAI-compatible API without GPU instances.
                </span>
              </h1>

              <div className="flex flex-wrap items-center gap-3 pt-2">
                {loggedIn && profile?.plan_status === "pro_trial" ? (
                  <Link
                    href="/dashboard/"
                    className="btn-primary inline-flex items-center gap-2 px-5 py-2.5 rounded-lg text-[14px]"
                  >
                    <span>Open console</span>
                    <ArrowRight className="w-4 h-4" />
                  </Link>
                ) : (
                  <button
                    type="button"
                    onClick={() => setProModalOpen(true)}
                    className="btn-primary inline-flex items-center gap-2 px-5 py-2.5 rounded-lg text-[14px]"
                  >
                    <span>Start free</span>
                    <ArrowRight className="w-4 h-4" />
                  </button>
                )}

                <a
                  href="#platform"
                  className="btn-outline inline-flex items-center px-5 py-2.5 rounded-lg text-[14px]"
                >
                  Explore SDK
                </a>
              </div>
            </div>
          </div>
        </section>

        {/* Interactive Product Surfaces — Apple #F5F5F7 Bento + Stripe #0F1419 Terminal */}
        <section id="platform" className="border-b border-[#EAECEF] bg-[#FFFFFF]">
          <div className="max-w-[1080px] mx-auto px-4 sm:px-8 py-14 sm:py-16 zg-grid-rails">
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-stretch">
              {/* Left Surface: Apple Stone Quantization & Telemetry Card */}
              <div className="lg:col-span-5 rounded-xl bg-[#F5F5F7] border border-[#E6E8EC] p-6 flex flex-col justify-between gap-6">
                <div className="space-y-5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[13px] font-semibold text-[#1D1D1F]">
                      Weight compression
                    </span>
                    <div className="zg-segmented !bg-[#E8E8ED]">
                      {(["Q4_K_M", "IQ2_XXS", "IQ1_S"] as const).map((q) => (
                        <button
                          key={q}
                          type="button"
                          onClick={() => setSelectedSpec(q)}
                          className={`zg-segment font-mono ${
                            selectedSpec === q ? "zg-segment-active" : ""
                          }`}
                        >
                          {q}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="rounded-lg bg-[#FFFFFF] border border-[#E6E8EC] p-4 space-y-3.5">
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="text-[13px] font-medium text-[#1D1D1F]">
                        {spec.title}
                      </span>
                      <span className="font-mono text-xs font-semibold text-[#0E7A4E] zg-tabular">
                        {spec.reduction}
                      </span>
                    </div>

                    <div className="space-y-1.5">
                      <div className="flex justify-between text-[11px] font-mono text-[#6E6E73] zg-tabular">
                        <span>FP16 source</span>
                        <span>16.00 bpw</span>
                      </div>
                      <div className="w-full h-1.5 rounded-full bg-[#E6E8EC] overflow-hidden">
                        <div className="h-full bg-[#B8BEC6] w-full" />
                      </div>
                    </div>

                    <div className="space-y-1.5">
                      <div className="flex justify-between text-[11px] font-mono text-[#1D1D1F] zg-tabular">
                        <span>{selectedSpec} GGUF</span>
                        <span className="font-semibold">{spec.bpw}</span>
                      </div>
                      <div className="w-full h-1.5 rounded-full bg-[#E6E8EC] overflow-hidden">
                        <div
                          style={{ width: `${spec.barPct}%` }}
                          className="h-full bg-[#1D1D1F] rounded-full"
                        />
                      </div>
                    </div>

                    <p className="text-xs text-[#6E6E73] leading-relaxed">
                      {spec.note}
                    </p>
                  </div>
                </div>

                {/* Measured Host Ledger */}
                <div className="space-y-2 pt-2 border-t border-[#E0E2E7]">
                  <div className="text-[11px] font-medium uppercase tracking-wider text-[#6E6E73]">
                    Measured on this host
                  </div>
                  {benchmarks.length > 0 ? (
                    <div className="divide-y divide-[#E6E8EC] rounded-lg bg-[#FFFFFF] border border-[#E6E8EC]">
                      {benchmarks.map((b, idx) => (
                        <div
                          key={`${b.model}-${b.preset}-${idx}`}
                          className="px-3.5 py-2.5 flex items-center justify-between gap-3 text-xs zg-tabular"
                        >
                          <div className="min-w-0">
                            <div className="font-mono text-[#1D1D1F] truncate">
                              {b.model.split("/").pop() || b.model}
                            </div>
                            <div className="font-mono text-[11px] text-[#6E6E73]">
                              {b.preset}
                              {b.original_mb && b.compressed_mb
                                ? ` · ${b.original_mb.toFixed(0)} → ${b.compressed_mb.toFixed(0)} MB`
                                : ""}
                            </div>
                          </div>
                          {b.tokens_per_sec ? (
                            <span className="shrink-0 font-mono font-semibold text-[#1D1D1F]">
                              {b.tokens_per_sec.toFixed(1)} tok/s
                            </span>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="text-xs text-[#6E6E73]">
                      {cpu?.cpu_model || "Pure-CPU runtime online"}
                    </div>
                  )}
                </div>
              </div>

              {/* Right Surface: Dark Developer SDK Inspector */}
              <div className="lg:col-span-7 rounded-xl bg-[#0F1419] border border-[#1E2630] text-[#F8FAFC] flex flex-col overflow-hidden">
                <div className="px-4 py-3 border-b border-[#1E2630] flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1">
                    {(
                      [
                        { id: "python", label: "Python" },
                        { id: "node", label: "Node.js" },
                        { id: "curl", label: "cURL" },
                      ] as const
                    ).map((t) => (
                      <button
                        key={t.id}
                        type="button"
                        onClick={() => setSdkTab(t.id)}
                        className={`px-2.5 py-1 rounded-md text-xs font-medium ${
                          sdkTab === t.id
                            ? "bg-[#1E2630] text-[#FFFFFF]"
                            : "text-[#94A3B8] hover:text-[#FFFFFF]"
                        }`}
                      >
                        {t.label}
                      </button>
                    ))}
                  </div>

                  <button
                    type="button"
                    onClick={copySnippet}
                    className="inline-flex items-center gap-1.5 text-xs text-[#94A3B8] hover:text-[#FFFFFF]"
                  >
                    {copiedCode ? (
                      <>
                        <Check className="w-3.5 h-3.5 text-[#34D399]" />
                        <span className="text-[#34D399]">Copied</span>
                      </>
                    ) : (
                      <>
                        <Copy className="w-3.5 h-3.5" />
                        <span>Copy</span>
                      </>
                    )}
                  </button>
                </div>

                <pre className="p-5 sm:p-6 flex-1 overflow-x-auto font-mono text-[12.5px] leading-[1.7] text-[#E2E8F0]">
                  {codeSnippets[sdkTab]}
                </pre>

                <div className="px-5 py-3 border-t border-[#1E2630] bg-[#0B0F13] flex flex-wrap items-center justify-between gap-2 text-[11.5px] font-mono text-[#94A3B8]">
                  <span>Endpoint: /v1/chat/completions</span>
                  <span>Streaming SSE · SHA-256 bearer keys</span>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Architecture — Quiet 3-Column Structural Grid */}
        <section id="architecture" className="border-b border-[#EAECEF] bg-[#F5F5F7]">
          <div className="max-w-[1080px] mx-auto px-4 sm:px-8 py-14 sm:py-16 zg-grid-rails space-y-8">
            <div className="max-w-[580px] space-y-2">
              <h2 className="text-[24px] sm:text-[28px] font-semibold tracking-[-0.024em] text-[#1D1D1F]">
                Built for commodity CPU memory.
              </h2>
              <p className="text-[15px] text-[#6E6E73] leading-relaxed">
                Compiled C++ kernels, memory-mapped weights, and multi-host tensor slicing replace idle GPU reservations.
              </p>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-px bg-[#E0E2E7] border border-[#E0E2E7] rounded-xl overflow-hidden">
              <div className="bg-[#FFFFFF] p-6 space-y-2">
                <h3 className="text-[15px] font-semibold text-[#1D1D1F]">
                  Streaming shard conversion
                </h3>
                <p className="text-[13.5px] text-[#6E6E73] leading-relaxed">
                  Safetensors shards convert sequentially with{" "}
                  <code className="font-mono text-xs text-[#1D1D1F]">mmap</code>{" "}
                  and purge intermediate files immediately to keep disk usage flat.
                </p>
              </div>

              <div className="bg-[#FFFFFF] p-6 space-y-2">
                <h3 className="text-[15px] font-semibold text-[#1D1D1F]">
                  Pooled CPU RPC clusters
                </h3>
                <p className="text-[13.5px] text-[#6E6E73] leading-relaxed">
                  Link Linux CPU hosts over{" "}
                  <code className="font-mono text-xs text-[#1D1D1F]">
                    rpc-server
                  </code>{" "}
                  to partition large quantized models across combined system RAM.
                </p>
              </div>

              <div className="bg-[#FFFFFF] p-6 space-y-2">
                <h3 className="text-[15px] font-semibold text-[#1D1D1F]">
                  Portable GGUF ownership
                </h3>
                <p className="text-[13.5px] text-[#1D1D1F] font-normal text-[#6E6E73] leading-relaxed">
                  Serve live via the OpenAI SDK, download standalone{" "}
                  <code className="font-mono text-xs text-[#1D1D1F]">.gguf</code>{" "}
                  artifacts, or push directly to Hugging Face Hub.
                </p>
              </div>
            </div>
          </div>
        </section>

        {/* Pricing — Clean Stripe Horizontal Plan Row over Subtle Atmospheric Backdrop */}
        <section id="pricing" className="relative overflow-hidden bg-[#FFFFFF]">
          <div
            aria-hidden="true"
            className="pointer-events-none select-none absolute inset-0 z-0"
          >
            <img
              src="/images/auth-atmosphere.jpg"
              alt=""
              className="w-full h-full object-cover object-center opacity-55"
            />
            <div
              className="absolute inset-0"
              style={{
                background:
                  "linear-gradient(to bottom, #FFFFFF 0%, rgba(255,255,255,0.35) 50%, #FFFFFF 100%)",
              }}
            />
          </div>
          <div className="relative z-10 max-w-[1080px] mx-auto px-4 sm:px-8 py-14 sm:py-18 zg-grid-rails">
            <div className="zg-glass-sheet rounded-xl p-6 sm:p-8 grid grid-cols-1 lg:grid-cols-12 gap-8 items-center">
              <div className="lg:col-span-7 space-y-3">
                <h2 className="text-[22px] sm:text-[26px] font-semibold tracking-[-0.022em] text-[#1D1D1F]">
                  Start building for $0.
                </h2>
                <p className="text-[14.5px] text-[#6E6E73] leading-relaxed max-w-lg">
                  Early Access includes your first month free with 25 compute
                  credits and 100,000 API tokens. No credit card is asked at
                  signup.
                </p>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-2 text-[13px] text-[#425466]">
                  <div className="flex items-center gap-2">
                    <Check className="w-4 h-4 text-[#1D1D1F] shrink-0" />
                    <span>25 model conversion &amp; compute credits</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <Check className="w-4 h-4 text-[#1D1D1F] shrink-0" />
                    <span>Q4_K_M, IQ3_XS, IQ2_XXS &amp; IQ1_S formats</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <Check className="w-4 h-4 text-[#1D1D1F] shrink-0" />
                    <span>OpenAI-compatible /v1 streaming API</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <Check className="w-4 h-4 text-[#1D1D1F] shrink-0" />
                    <span>Direct .gguf download &amp; Hub export</span>
                  </div>
                </div>
              </div>

              <div className="lg:col-span-5 lg:border-l lg:border-[#E6E8EC] lg:pl-8 space-y-4">
                <div>
                  <div className="text-xs font-medium text-[#6E6E73]">
                    Early Access Pro
                  </div>
                  <div className="flex items-baseline gap-2 mt-1">
                    <span className="text-[36px] font-semibold tracking-[-0.03em] text-[#1D1D1F] zg-tabular">
                      $0
                    </span>
                    <span className="text-[13px] text-[#6E6E73]">
                      first month · no card required
                    </span>
                  </div>
                </div>

                <button
                  type="button"
                  onClick={() => setProModalOpen(true)}
                  className="btn-primary w-full h-11 rounded-lg text-[14px] inline-flex items-center justify-center gap-2"
                >
                  <span>Activate free workspace</span>
                  <ArrowRight className="w-4 h-4" />
                </button>
              </div>
            </div>
          </div>
        </section>
      </main>

      {/* Quiet Editorial Footer */}
      <footer className="border-t border-[#EAECEF] bg-[#FFFFFF]">
        <div className="max-w-[1080px] mx-auto px-4 sm:px-8 py-7 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 text-xs text-[#6E6E73]">
          <div className="flex items-center gap-3">
            <ZeroGpuLogo size="sm" />
            <span>Pure-CPU model compression &amp; inference</span>
          </div>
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

      <ProTrialModal
        open={proModalOpen}
        onClose={() => setProModalOpen(false)}
        existingProfile={profile}
      />
    </div>
  );
}
