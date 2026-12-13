"use client";

import React, { useCallback, useEffect, useState } from "react";
import ConsoleShell from "@/components/ConsoleShell";
import ProTrialModal from "@/components/ProTrialModal";
import QuotaBanner from "@/components/QuotaBanner";
import { UserProfile, apiFetch } from "@/components/api";
import { Check, Loader2 } from "lucide-react";

interface UsageLogItem {
  id: number;
  model: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  latency_ms: number;
  created_at: string | null;
}

interface TransactionItem {
  id: number;
  provider: string;
  provider_session_id: string;
  amount_usd: number;
  status: string;
  created_at: string | null;
}

interface BillingSummary {
  enable_payments: boolean;
  plan_status: string;
  compute_credits: number;
  compute_credits_max: number;
  full_name?: string | null;
  build_use_case?: string | null;
  trial_activated_at?: string | null;
  has_pending_credit_request?: boolean;
  credit_balance_usd: number;
  free_daily_tokens_remaining: number;
  free_daily_tokens_limit: number;
  price_per_1m_tokens: number;
  usage_logs: UsageLogItem[];
  transactions?: TransactionItem[];
}

export default function BillingPage() {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [summary, setSummary] = useState<BillingSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [proModalOpen, setProModalOpen] = useState(false);

  const loadSummary = useCallback(() => {
    Promise.all([
      apiFetch<BillingSummary>("/api/billing/ledger"),
      apiFetch<UserProfile>("/api/auth/me"),
    ])
      .then(([sumRes, meRes]) => {
        setSummary(sumRes);
        setProfile(meRes);
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    loadSummary();
  }, [loadSummary]);

  const credits = summary?.compute_credits ?? profile?.compute_credits ?? 0;
  const maxCredits =
    summary?.compute_credits_max ?? profile?.compute_credits_max ?? 25;
  const planStatus = summary?.plan_status || profile?.plan_status || "free";
  const isProActive = planStatus === "pro_trial";

  return (
    <ConsoleShell
      activeTab="billing"
      profile={profile}
      onProfileLoaded={setProfile}
    >
      <div className="space-y-8">
        <div className="flex flex-col sm:flex-row sm:items-baseline justify-between gap-3 pb-5 border-b border-[#E6E8EC]">
          <div>
            <h1 className="text-[24px] font-semibold tracking-[-0.024em] text-[#1D1D1F]">
              Billing &amp; usage
            </h1>
            <p className="text-[13.5px] text-[#6E6E73] mt-1">
              Plan status, compute credit balance, and recent inference usage.
            </p>
          </div>
          {!isProActive && (
            <button
              type="button"
              onClick={() => setProModalOpen(true)}
              className="btn-primary px-4 py-2 rounded-lg text-xs shrink-0"
            >
              Activate $0 plan
            </button>
          )}
        </div>

        <QuotaBanner
          profile={profile}
          onOpenProModal={() => setProModalOpen(true)}
          onUpdated={loadSummary}
        />

        {loading ? (
          <div className="zg-card rounded-xl p-8 flex items-center justify-center gap-2 text-xs text-[#6E6E73]">
            <Loader2 className="w-4 h-4 animate-spin text-[#1D1D1F]" />
            <span>Loading billing summary...</span>
          </div>
        ) : (
          <>
            {/* 3 Metric Ledger Cards */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 zg-tabular">
              <div className="zg-card rounded-xl p-5 space-y-1.5">
                <div className="text-xs text-[#6E6E73]">Current plan</div>
                <div className="text-[17px] font-semibold text-[#1D1D1F]">
                  {isProActive
                    ? "Early Access Pro ($0)"
                    : planStatus === "PENDING_APPROVAL"
                    ? "Pending review"
                    : "Starter"}
                </div>
                <div className="text-xs text-[#6E6E73]">
                  {summary?.trial_activated_at
                    ? `Active since ${new Date(
                        summary.trial_activated_at
                      ).toLocaleDateString()}`
                    : "No payment method required"}
                </div>
              </div>

              <div className="zg-card rounded-xl p-5 space-y-2">
                <div className="text-xs text-[#6E6E73]">Compute credits</div>
                <div className="font-mono text-[22px] font-semibold text-[#1D1D1F]">
                  {credits} <span className="text-sm font-normal text-[#6E6E73]">/ {maxCredits}</span>
                </div>
                <div className="w-full h-1.5 rounded-full bg-[#EFEFF2] overflow-hidden">
                  <div
                    style={{
                      width: `${Math.min(
                        100,
                        Math.round((credits / Math.max(1, maxCredits)) * 100)
                      )}%`,
                    }}
                    className="h-full bg-[#1D1D1F] rounded-full"
                  />
                </div>
              </div>

              <div className="zg-card rounded-xl p-5 space-y-1.5">
                <div className="text-xs text-[#6E6E73]">Daily token allowance</div>
                <div className="font-mono text-[22px] font-semibold text-[#1D1D1F]">
                  {(
                    summary?.free_daily_tokens_remaining ?? 0
                  ).toLocaleString()}
                </div>
                <div className="text-xs text-[#6E6E73]">
                  of {(summary?.free_daily_tokens_limit ?? 100000).toLocaleString()} tokens / day
                </div>
              </div>
            </div>

            {/* Plan Details */}
            <div className="rounded-xl bg-[#F5F5F7] border border-[#E6E8EC] p-5 sm:p-6 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <div className="space-y-1">
                <div className="text-[15px] font-semibold text-[#1D1D1F]">
                  Early Access Pro · $0 first month
                </div>
                <p className="text-[13px] text-[#6E6E73]">
                  1 credit per model conversion · IQ2_XS, IQ3_XXS, IQ1_S, and Q4_K_M formats included.
                </p>
              </div>
              {isProActive ? (
                <span className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#FFFFFF] border border-[#E6E8EC] text-xs font-medium text-[#1D1D1F] shrink-0">
                  <Check className="w-3.5 h-3.5 text-[#0E7A4E]" />
                  <span>Active</span>
                </span>
              ) : (
                <button
                  type="button"
                  onClick={() => setProModalOpen(true)}
                  className="btn-primary px-4 py-2 rounded-lg text-xs shrink-0"
                >
                  Activate $0 plan
                </button>
              )}
            </div>

            {/* Transactions Ledger */}
            <section className="space-y-3">
              <h2 className="text-[15px] font-semibold text-[#1D1D1F]">
                Transactions
              </h2>
              {!summary?.transactions || summary.transactions.length === 0 ? (
                <div className="rounded-xl bg-[#F5F5F7] border border-[#E6E8EC] p-8 text-center text-[13.5px] text-[#6E6E73]">
                  No transactions yet.
                </div>
              ) : (
                <div className="zg-card rounded-xl overflow-hidden">
                  <table className="w-full text-left border-collapse text-[13px] zg-tabular">
                    <thead>
                      <tr className="bg-[#F7F8FA] border-b border-[#E6E8EC] text-[11.5px] font-medium text-[#6E6E73]">
                        <th className="py-2.5 px-4">Reference</th>
                        <th className="py-2.5 px-3">Amount</th>
                        <th className="py-2.5 px-3">Status</th>
                        <th className="py-2.5 px-4 text-right hidden sm:table-cell">
                          Date
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#EDF0F4]">
                      {summary.transactions.map((t) => (
                        <tr key={t.id} className="hover:bg-[#FAFAFC]">
                          <td className="py-3 px-4 font-mono text-xs text-[#1D1D1F] break-all">
                            {t.provider_session_id}
                          </td>
                          <td className="py-3 px-3 font-mono text-xs text-[#1D1D1F]">
                            ${t.amount_usd.toFixed(2)}
                          </td>
                          <td className="py-3 px-3 font-mono text-xs text-[#6E6E73]">
                            {t.status}
                          </td>
                          <td className="py-3 px-4 font-mono text-xs text-[#6E6E73] text-right hidden sm:table-cell">
                            {t.created_at
                              ? new Date(t.created_at).toLocaleDateString()
                              : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* Usage Ledger */}
            <section className="space-y-3">
              <h2 className="text-[15px] font-semibold text-[#1D1D1F]">
                Recent inference requests
              </h2>
              {!summary?.usage_logs || summary.usage_logs.length === 0 ? (
                <div className="rounded-xl bg-[#F5F5F7] border border-[#E6E8EC] p-8 text-center text-[13.5px] text-[#6E6E73]">
                  No API requests recorded yet.
                </div>
              ) : (
                <div className="zg-card rounded-xl overflow-hidden">
                  <table className="w-full text-left border-collapse text-[13px] zg-tabular">
                    <thead>
                      <tr className="bg-[#F7F8FA] border-b border-[#E6E8EC] text-[11.5px] font-medium text-[#6E6E73]">
                        <th className="py-2.5 px-4">Model</th>
                        <th className="py-2.5 px-3">Tokens</th>
                        <th className="py-2.5 px-3">Latency</th>
                        <th className="py-2.5 px-4 text-right hidden sm:table-cell">
                          Time
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#EDF0F4]">
                      {summary.usage_logs.slice(0, 20).map((log) => (
                        <tr key={log.id} className="hover:bg-[#FAFAFC]">
                          <td className="py-3 px-4 font-mono text-xs text-[#1D1D1F] break-all">
                            {log.model}
                          </td>
                          <td className="py-3 px-3 font-mono text-xs text-[#1D1D1F]">
                            {log.total_tokens.toLocaleString()}
                          </td>
                          <td className="py-3 px-3 font-mono text-xs text-[#6E6E73]">
                            {Math.round(log.latency_ms)} ms
                          </td>
                          <td className="py-3 px-4 font-mono text-xs text-[#6E6E73] text-right hidden sm:table-cell">
                            {log.created_at
                              ? new Date(log.created_at).toLocaleString()
                              : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}
      </div>

      <ProTrialModal
        open={proModalOpen}
        onClose={() => setProModalOpen(false)}
        existingProfile={profile}
        onActivated={loadSummary}
      />
    </ConsoleShell>
  );
}
