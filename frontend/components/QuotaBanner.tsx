"use client";

import React, { useState } from "react";
import { Check, Loader2 } from "lucide-react";
import { UserProfile, apiFetch } from "./api";

interface QuotaBannerProps {
  profile: UserProfile | null;
  onOpenProModal?: () => void;
  onUpdated?: () => void;
}

export default function QuotaBanner({
  profile,
  onOpenProModal,
  onUpdated,
}: QuotaBannerProps) {
  const [requesting, setRequesting] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [errMsg, setErrMsg] = useState<string | null>(null);

  if (!profile || profile.is_admin) return null;

  if (profile.plan_status === "PENDING_APPROVAL") {
    return (
      <div className="rounded-lg bg-[#F5F5F7] border border-[#E6E8EC] px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-[13px]">
        <div>
          <span className="font-medium text-[#1D1D1F]">Account pending review.</span>{" "}
          <span className="text-[#6E6E73]">
            Your 25 starter compute credits will be enabled shortly.
          </span>
        </div>
      </div>
    );
  }

  if (profile.plan_status === "free" && !profile.trial_activated_at && onOpenProModal) {
    return (
      <div className="rounded-lg bg-[#F5F5F7] border border-[#E6E8EC] px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="text-[13px]">
          <span className="font-semibold text-[#1D1D1F]">Activate Early Access ($0)</span>
          <span className="text-[#6E6E73] ml-2">
            Includes 25 compute credits and 100,000 API tokens. No card required.
          </span>
        </div>
        <button
          type="button"
          onClick={onOpenProModal}
          className="btn-primary px-3.5 py-1.5 rounded-md text-xs shrink-0"
        >
          Activate $0 plan
        </button>
      </div>
    );
  }

  if ((profile.compute_credits ?? 0) > 0) return null;

  const isPending = submitted || Boolean(profile.has_pending_credit_request);

  const handleRequestCredits = async () => {
    setErrMsg(null);
    setRequesting(true);
    try {
      await apiFetch("/api/billing/request-credits", {
        method: "POST",
        body: JSON.stringify({
          reason: "Additional compute credits requested from console",
        }),
      });
      setSubmitted(true);
      onUpdated?.();
    } catch (err: unknown) {
      setErrMsg(
        err instanceof Error ? err.message : "Could not submit request."
      );
    } finally {
      setRequesting(false);
    }
  };

  return (
    <div
      role="region"
      aria-label="Credit balance notice"
      className="rounded-lg bg-[#F5F5F7] border border-[#E6E8EC] px-4 py-3 space-y-1.5"
    >
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="text-[13px]">
          <span className="font-semibold text-[#1D1D1F]">0 credits remaining.</span>{" "}
          <span className="text-[#6E6E73]">
            Request a free refill to continue converting models.
          </span>
        </div>

        {isPending ? (
          <span className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-[#FFFFFF] border border-[#E6E8EC] text-xs font-medium text-[#1D1D1F] shrink-0">
            <Check className="w-3.5 h-3.5 text-[#0E7A4E]" />
            <span>Request sent</span>
          </span>
        ) : (
          <button
            type="button"
            disabled={requesting}
            onClick={handleRequestCredits}
            className="btn-primary inline-flex items-center justify-center gap-1.5 px-3.5 py-1.5 rounded-md text-xs shrink-0"
          >
            {requesting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            <span>Request credits</span>
          </button>
        )}
      </div>
      {errMsg && <div className="text-xs text-[#C92A2A]">{errMsg}</div>}
    </div>
  );
}
