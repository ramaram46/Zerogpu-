"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import ConsoleShell from "@/components/ConsoleShell";
import ZeroGpuLogo from "@/components/ZeroGpuLogo";
import { UserProfile, apiFetch, getJwtToken, logoutSession } from "@/components/api";
import {
  Check,
  Copy,
  Download,
  Lock,
  Loader2,
  Network,
  Plus,
  RefreshCw,
  Trash2,
} from "lucide-react";

interface SwarmNodeItem {
  id: number;
  name: string;
  host_port: string;
  cpu_cores: number;
  free_ram_mb: number;
  is_online: boolean;
  latency_ms: number | null;
  last_checked_at: string | null;
}

interface CreditRequestItem {
  id: number;
  user_id: number;
  email: string;
  full_name: string | null;
  reason: string | null;
  requested_credits: number;
  status: string;
  created_at: string | null;
}

interface InviteCodeItem {
  id: number;
  code: string;
  credits: number;
  note: string | null;
  is_used: boolean;
  used_by_email: string | null;
  created_at: string | null;
}

interface AdminUserRow {
  id: number;
  email: string;
  canonical_email: string | null;
  full_name: string | null;
  plan_status: string;
  compute_credits: number;
  build_use_case: string | null;
  signup_ip: string | null;
  credit_balance_usd: number;
  free_daily_tokens_remaining: number;
  models_count: number;
  api_calls: number;
  tokens_served: number;
  created_at: string | null;
}

interface AdminOverview {
  kpis: {
    total_users: number;
    active_pro_trials: number;
    pending_approvals: number;
    pending_credit_requests: number;
    total_models: number;
    ready_models: number;
    total_api_calls: number;
    total_tokens_served: number;
    total_revenue_usd: number;
    disk_free_gb: number;
  };
  settings: {
    registration_mode: "pro_trial_open" | "approval_required" | "invite_only";
    admin_email: string;
    r2_storage_configured?: boolean;
    private_mesh_enforced?: boolean;
    enable_payments: boolean;
    free_daily_tokens: number;
  };
  swarm: {
    summary: {
      online_nodes: number;
      total_cores: number;
      free_ram_mb: number;
      rpc_arg: string;
    };
    nodes: SwarmNodeItem[];
  };
  credit_requests: CreditRequestItem[];
  invite_codes: InviteCodeItem[];
  users: AdminUserRow[];
}

type GateState = "checking" | "stealth_404" | "pin_required" | "unlocked";

export default function AdminPage() {
  const [gate, setGate] = useState<GateState>("checking");
  const [pinInput, setPinInput] = useState("");
  const [pinError, setPinError] = useState<string | null>(null);
  const [pinSubmitting, setPinSubmitting] = useState(false);

  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [data, setData] = useState<AdminOverview | null>(null);
  const [loadingData, setLoadingData] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Invite Code Generator inputs
  const [inviteNote, setInviteNote] = useState("");
  const [copiedCode, setCopiedCode] = useState<string | null>(null);

  // Distributed CPU Swarm Node inputs
  const [nodeName, setNodeName] = useState("");
  const [nodeHostPort, setNodeHostPort] = useState("");
  const [nodeCores, setNodeCores] = useState("8");
  const [nodeRamMb, setNodeRamMb] = useState("16384");
  const [probingSwarm, setProbingSwarm] = useState(false);

  const loadOverview = useCallback(async () => {
    setLoadingData(true);
    try {
      const [ov, me] = await Promise.all([
        apiFetch<AdminOverview>("/api/admin/overview"),
        apiFetch<UserProfile>("/api/auth/me"),
      ]);
      setData(ov);
      setProfile(me);
      setGate("unlocked");
    } catch (err: any) {
      if (err?.status === 404) {
        setGate("stealth_404");
      } else if (err?.status === 401) {
        setGate("pin_required");
      } else {
        setError(err?.message || "Failed to load admin overview.");
      }
    } finally {
      setLoadingData(false);
    }
  }, []);

  useEffect(() => {
    const token = getJwtToken();
    fetch("/api/admin/session-status", {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      credentials: "same-origin",
      cache: "no-store",
    })
      .then(async (res) => {
        if (!res.ok) {
          setGate("stealth_404");
          return;
        }
        const st = await res.json();
        if (st.pin_unlocked) {
          await loadOverview();
        } else {
          setGate("pin_required");
        }
      })
      .catch(() => {
        setGate("stealth_404");
      });
  }, [loadOverview]);

  const handleUnlockPin = async (e: React.FormEvent) => {
    e.preventDefault();
    setPinError(null);
    const cleanPin = pinInput.trim();
    if (!/^[0-9]{6}$/.test(cleanPin)) {
      setPinError("Enter your 6-digit numeric Admin PIN.");
      return;
    }

    setPinSubmitting(true);
    try {
      const token = getJwtToken();
      const res = await fetch("/api/admin/unlock-pin", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ pin: cleanPin }),
      });
      if (res.status === 404) {
        setGate("stealth_404");
        return;
      }
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body?.detail || "Invalid 6-digit Admin PIN.");
      }
      setPinInput("");
      await loadOverview();
    } catch (err: unknown) {
      setPinError(
        err instanceof Error ? err.message : "PIN verification failed."
      );
    } finally {
      setPinSubmitting(false);
    }
  };

  const handleLockSession = async () => {
    await logoutSession();
    window.location.href = "/auth/login/";
  };

  const handleSetRegMode = async (
    mode: "pro_trial_open" | "approval_required" | "invite_only"
  ) => {
    setError(null);
    setMessage(null);
    try {
      await apiFetch("/api/admin/settings", {
        method: "POST",
        body: JSON.stringify({ registration_mode: mode }),
      });
      setMessage(`Registration mode switched to ${mode}.`);
      await loadOverview();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not update mode.");
    }
  };

  const handleGenerateInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setMessage(null);
    try {
      const res = await apiFetch<{ codes: string[] }>(
        "/api/admin/invite-codes",
        {
          method: "POST",
          body: JSON.stringify({
            credits: 25,
            count: 1,
            note: inviteNote.trim() || undefined,
          }),
        }
      );
      setInviteNote("");
      setMessage(`Generated single-use invite code: ${res.codes?.[0] || ""}`);
      await loadOverview();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to create invite.");
    }
  };

  const handleCreditDecision = async (
    ticketId: number,
    action: "approve" | "reject",
    grantCredits = 25
  ) => {
    setError(null);
    setMessage(null);
    try {
      await apiFetch(`/api/admin/credit-requests/${ticketId}/decision`, {
        method: "POST",
        body: JSON.stringify({ action, grant_credits: grantCredits }),
      });
      setMessage(
        action === "approve"
          ? `Approved ticket #${ticketId} (+${grantCredits} compute credits).`
          : `Rejected ticket #${ticketId}.`
      );
      await loadOverview();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Action failed.");
    }
  };

  const handleApproveUser = async (userId: number) => {
    setError(null);
    setMessage(null);
    try {
      await apiFetch(`/api/admin/users/${userId}/approve`, { method: "POST" });
      setMessage(`Approved user #${userId} with 25 Pure-CPU Compute Credits.`);
      await loadOverview();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Approval failed.");
    }
  };

  const handleGrantCredits = async (userId: number, addCredits: number) => {
    setError(null);
    setMessage(null);
    try {
      await apiFetch(`/api/admin/users/${userId}/balance`, {
        method: "POST",
        body: JSON.stringify({ add_credits: addCredits }),
      });
      setMessage(`Granted +${addCredits} Pure-CPU Compute Credits to user #${userId}.`);
      await loadOverview();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Grant failed.");
    }
  };

  const handleAddSwarmNode = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setMessage(null);
    try {
      await apiFetch("/api/admin/swarm/nodes", {
        method: "POST",
        body: JSON.stringify({
          name: nodeName.trim(),
          host_port: nodeHostPort.trim(),
          cpu_cores: parseInt(nodeCores, 10) || 4,
          free_ram_mb: parseInt(nodeRamMb, 10) || 8192,
        }),
      });
      setNodeName("");
      setNodeHostPort("");
      setMessage("Registered pure-CPU RPC Swarm node.");
      await loadOverview();
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Could not register swarm node."
      );
    }
  };

  const handleRefreshSwarm = async () => {
    setProbingSwarm(true);
    try {
      await apiFetch("/api/admin/swarm/refresh", { method: "POST" });
      await loadOverview();
    } catch {
      // ignore
    } finally {
      setProbingSwarm(false);
    }
  };

  const handleDeleteSwarmNode = async (id: number) => {
    try {
      await apiFetch(`/api/admin/swarm/nodes/${id}`, { method: "DELETE" });
      await loadOverview();
    } catch {
      // ignore
    }
  };

  const handleExportCsv = async () => {
    const token = getJwtToken();
    const res = await fetch("/api/admin/export-users.csv", {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      credentials: "same-origin",
    });
    if (!res.ok) return;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "zerogpu-users.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  // Layer 3: Stealth 404 Not Found for any anonymous or non-ADMIN_EMAIL user
  if (gate === "checking") {
    return <div className="min-h-screen bg-[#FFFFFF]" />;
  }

  if (gate === "stealth_404") {
    return (
      <div className="min-h-screen bg-[#FFFFFF] text-[#1D1D1F] flex flex-col items-center justify-center px-4">
        <div className="max-w-sm w-full text-center space-y-4">
          <div className="font-mono text-sm text-[#6E6E73]">404</div>
          <h1 className="claude-heading text-2xl text-[#1D1D1F]">
            Page not found
          </h1>
          <p className="text-xs sm:text-sm text-[#6E6E73]">
            The requested URL does not exist on this server.
          </p>
          <div className="pt-2">
            <Link
              href="/"
              className="btn-outline inline-flex items-center px-4 py-2 rounded-md text-xs sm:text-sm"
            >
              Return home
            </Link>
          </div>
        </div>
      </div>
    );
  }

  // Layer 4: Secondary 6-Digit PIN Gate (Constant-Time HMAC Verified -> 2h HttpOnly Cookie)
  if (gate === "pin_required") {
    return (
      <div className="min-h-screen bg-[#FFFFFF] text-[#1D1D1F] flex flex-col items-center justify-center px-4">
        <div className="max-w-sm w-full space-y-5">
          <div className="space-y-2">
            <ZeroGpuLogo size="sm" />
            <h1 className="claude-subheading text-xl text-[#1D1D1F] pt-1">
              Secondary Admin PIN Required
            </h1>
            <p className="text-xs text-[#6E6E73]">
              Identity verified via ADMIN_EMAIL. Enter your 6-digit ADMIN_PIN to unlock a 2-hour HttpOnly session.
            </p>
          </div>

          <form
            onSubmit={handleUnlockPin}
            className="flat-card rounded-lg p-5 space-y-4"
          >
            {pinError && (
              <div
                role="alert"
                className="p-3 rounded-md bg-[#FEF2F2] border border-[#FECACA] text-xs text-[#B91C1C]"
              >
                {pinError}
              </div>
            )}

            <div className="space-y-1.5">
              <label
                htmlFor="admin-pin-input"
                className="block text-xs font-medium text-[#1D1D1F]"
              >
                6-Digit Security PIN
              </label>
              <input
                id="admin-pin-input"
                type="password"
                inputMode="numeric"
                maxLength={6}
                required
                autoFocus
                value={pinInput}
                onChange={(e) =>
                  setPinInput(e.target.value.replace(/[^0-9]/g, "").slice(0, 6))
                }
                placeholder="••••••"
                className="flat-input w-full h-11 px-3 rounded-md font-mono tracking-[0.35em] text-center"
              />
            </div>

            <button
              type="submit"
              disabled={pinSubmitting}
              className="btn-teal w-full h-10 rounded-md text-sm inline-flex items-center justify-center gap-2"
            >
              {pinSubmitting ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Lock className="w-3.5 h-3.5" />
              )}
              <span>Unlock Command Center</span>
            </button>
          </form>
        </div>
      </div>
    );
  }

  return (
    <ConsoleShell
      activeTab="admin"
      profile={profile}
      onProfileLoaded={setProfile}
    >
      <div className="space-y-6">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <div className="text-xs font-medium text-[#6E6E73] mb-1">Admin</div>
            <h1 className="claude-heading text-2xl sm:text-3xl">
              Founder Command Center
            </h1>
            <p className="text-xs sm:text-sm text-[#6E6E73] mt-1">
              Signed in as {data?.settings.admin_email} · Stealth 404 shield active for all non-admin visitors.
            </p>
          </div>
          <div className="flex flex-wrap sm:flex-nowrap items-center gap-2 shrink-0">
            <Link
              href="/dashboard/"
              className="btn-outline inline-flex items-center gap-1.5 px-3 py-2 rounded-md text-xs"
            >
              <span>Open User Console</span>
            </Link>
            <button
              type="button"
              onClick={handleExportCsv}
              className="btn-outline inline-flex items-center gap-1.5 px-3 py-2 rounded-md text-xs"
            >
              <Download className="w-3.5 h-3.5" />
              <span>Export CSV</span>
            </button>
            <button
              type="button"
              onClick={handleLockSession}
              className="btn-teal inline-flex items-center gap-1.5 px-3 py-2 rounded-md text-xs"
            >
              <Lock className="w-3.5 h-3.5" />
              <span>Sign out Admin</span>
            </button>
          </div>
        </div>

        {message && (
          <div className="p-3 rounded-md bg-[#F7F8FA] border border-[#E6E8EC] text-xs font-medium text-[#1D1D1F]">
            {message}
          </div>
        )}
        {error && (
          <div className="p-3 rounded-md bg-[#FEF2F2] border border-[#FECACA] text-xs text-[#B91C1C]">
            {error}
          </div>
        )}

        {loadingData && !data ? (
          <div className="flat-card rounded-lg p-8 flex items-center justify-center gap-2 text-sm text-[#6E6E73]">
            <Loader2 className="w-4 h-4 animate-spin text-[#1D1D1F]" />
            <span>Loading admin telemetry...</span>
          </div>
        ) : data ? (
          <>
            {/* KPI Strip */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="flat-card rounded-lg p-3.5">
                <div className="text-[11px] text-[#6E6E73]">Total Users</div>
                <div className="font-mono text-xl font-bold text-[#1D1D1F] mt-0.5">
                  {data.kpis.total_users}
                </div>
              </div>
              <div className="flat-card rounded-lg p-3.5">
                <div className="text-[11px] text-[#6E6E73]">
                  Active $0 Pro Trials
                </div>
                <div className="font-mono text-xl font-bold text-[#1D1D1F] mt-0.5">
                  {data.kpis.active_pro_trials}
                </div>
              </div>
              <div className="flat-card rounded-lg p-3.5">
                <div className="text-[11px] text-[#6E6E73]">
                  Credit Requests
                </div>
                <div className="font-mono text-xl font-bold text-[#1D1D1F] mt-0.5">
                  {data.kpis.pending_credit_requests}
                </div>
              </div>
              <div className="flat-card rounded-lg p-3.5">
                <div className="text-[11px] text-[#6E6E73]">
                  Ready GGUF · Free Disk
                </div>
                <div className="font-mono text-xl font-bold text-[#1D1D1F] mt-0.5">
                  {data.kpis.ready_models} · {data.kpis.disk_free_gb}G
                </div>
              </div>
            </div>

            {/* Section 1: Registration Anti-Abuse Mode & Invite Codes */}
            <section className="flat-panel rounded-lg p-4 sm:p-5 space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <h2 className="claude-subheading text-base sm:text-lg text-[#1D1D1F]">
                    Registration &amp; Anti-Abuse Mode
                  </h2>
                  <p className="text-xs text-[#6E6E73]">
                    Switch signup admission live without restarting the container.
                  </p>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {(
                    [
                      { id: "pro_trial_open", label: "Open $0 Pro Trial" },
                      { id: "approval_required", label: "Manual Approval" },
                      { id: "invite_only", label: "Invite-Only" },
                    ] as const
                  ).map((m) => {
                    const active = data.settings.registration_mode === m.id;
                    return (
                      <button
                        key={m.id}
                        type="button"
                        onClick={() => handleSetRegMode(m.id)}
                        className={
                          active
                            ? "btn-teal px-3 py-1.5 rounded-md text-xs"
                            : "btn-outline px-3 py-1.5 rounded-md text-xs"
                        }
                      >
                        {m.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              <form
                onSubmit={handleGenerateInvite}
                className="pt-3 border-t border-[#E6E8EC] flex flex-col sm:flex-row gap-2"
              >
                <input
                  type="text"
                  value={inviteNote}
                  onChange={(e) => setInviteNote(e.target.value)}
                  placeholder="Optional invite note (e.g. Early partner team)"
                  className="flat-input flex-1 h-9 px-3 rounded-md text-xs"
                />
                <button
                  type="submit"
                  className="btn-outline h-9 px-3.5 rounded-md text-xs inline-flex items-center justify-center gap-1.5 shrink-0"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>Generate Single-Use Invite Code (25 cr)</span>
                </button>
              </form>

              {data.invite_codes.length > 0 && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {data.invite_codes.slice(0, 6).map((ic) => (
                    <div
                      key={ic.id}
                      className="p-2.5 rounded-md bg-[#F7F8FA] border border-[#E6E8EC] flex items-center justify-between gap-2 text-xs"
                    >
                      <div className="min-w-0">
                        <div className="font-mono font-semibold text-[#1D1D1F]">
                          {ic.code}
                        </div>
                        <div className="text-[11px] text-[#6E6E73] truncate">
                          {ic.is_used
                            ? `Used by ${ic.used_by_email || "user"}`
                            : `Unused · ${ic.credits} cr${
                                ic.note ? ` · ${ic.note}` : ""
                              }`}
                        </div>
                      </div>
                      {!ic.is_used && (
                        <button
                          type="button"
                          onClick={() => {
                            navigator.clipboard.writeText(ic.code);
                            setCopiedCode(ic.code);
                            setTimeout(() => setCopiedCode(null), 1500);
                          }}
                          className="btn-outline px-2 py-1 rounded text-[11px] inline-flex items-center gap-1 shrink-0"
                        >
                          {copiedCode === ic.code ? (
                            <Check className="w-3 h-3 text-[#0E7A4E]" />
                          ) : (
                            <Copy className="w-3 h-3" />
                          )}
                          <span>Copy</span>
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Section 2: Priority Credit Requests Queue */}
            <section className="flat-panel rounded-lg p-4 sm:p-5 space-y-3">
              <h2 className="claude-subheading text-base sm:text-lg text-[#1D1D1F]">
                Priority Credit Requests ({data.credit_requests.length})
              </h2>
              {data.credit_requests.length === 0 ? (
                <p className="text-xs text-[#6E6E73]">
                  No credit refill tickets yet.
                </p>
              ) : (
                <div className="space-y-2">
                  {data.credit_requests.map((cr) => (
                    <div
                      key={cr.id}
                      className="p-3 rounded-md bg-[#F7F8FA] border border-[#E6E8EC] flex flex-col sm:flex-row sm:items-center justify-between gap-2.5"
                    >
                      <div className="min-w-0">
                        <div className="text-xs font-semibold text-[#1D1D1F] break-all">
                          #{cr.id} · {cr.email}
                          {cr.full_name ? ` (${cr.full_name})` : ""}
                        </div>
                        <div className="text-xs text-[#6E6E73] mt-0.5">
                          {cr.reason || "Quota refill request"} · Status:{" "}
                          <span className="font-mono text-[#1D1D1F]">
                            {cr.status}
                          </span>
                        </div>
                      </div>
                      {cr.status === "PENDING" && (
                        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                          {[10, 25, 50].map((amt) => (
                            <button
                              key={amt}
                              type="button"
                              onClick={() =>
                                handleCreditDecision(cr.id, "approve", amt)
                              }
                              className="btn-teal px-2.5 py-1 rounded text-xs font-mono"
                            >
                              +{amt} cr
                            </button>
                          ))}
                          <button
                            type="button"
                            onClick={() =>
                              handleCreditDecision(cr.id, "reject", 25)
                            }
                            className="btn-outline px-2.5 py-1 rounded text-xs text-[#B91C1C]"
                          >
                            Reject
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Section 3: Distributed Pure-CPU Swarm Registry (ggml-rpc-server) */}
            <section className="flat-panel rounded-lg p-4 sm:p-5 space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Network className="w-4 h-4 text-[#1D1D1F]" />
                  <div>
                    <h2 className="claude-subheading text-base sm:text-lg text-[#1D1D1F]">
                      Distributed Pure-CPU Swarm (rpc-server)
                    </h2>
                    <p className="text-xs text-[#6E6E73]">
                      Pool RAM across remote CPU nodes for 70B to 1T–2T MoE IQ1_S / IQ2_XXS models.
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={probingSwarm}
                  onClick={handleRefreshSwarm}
                  className="btn-outline inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs self-start sm:self-auto"
                >
                  <RefreshCw
                    className={`w-3.5 h-3.5 ${
                      probingSwarm ? "animate-spin" : ""
                    }`}
                  />
                  <span>Probe Nodes</span>
                </button>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                <div className="p-2.5 rounded-md bg-[#F7F8FA] border border-[#E6E8EC] flex items-center justify-between gap-2">
                  <span className="text-[#6E6E73]">Swarm Network Policy</span>
                  <span className="font-mono font-semibold text-[#1D1D1F]">
                    {data.settings.private_mesh_enforced !== false
                      ? "Private Mesh (Tailscale / LAN)"
                      : "Public WAN Allowed"}
                  </span>
                </div>
                <div className="p-2.5 rounded-md bg-[#F7F8FA] border border-[#E6E8EC] flex items-center justify-between gap-2">
                  <span className="text-[#6E6E73]">Artifact Persistence</span>
                  <span className="font-mono font-semibold text-[#1D1D1F]">
                    {data.settings.r2_storage_configured
                      ? "Cloudflare R2 + Local NVMe"
                      : "Local Disk (/data/models)"}
                  </span>
                </div>
              </div>

              <div className="p-2.5 rounded-md bg-[#F7F8FA] border border-[#E6E8EC] font-mono text-[11px] text-[#1D1D1F] overflow-x-auto">
                Tailscale / LAN worker cmd: ./engine/bin/rpc-server -H 100.x.y.z -p 50052
              </div>

              <form
                onSubmit={handleAddSwarmNode}
                className="grid grid-cols-1 sm:grid-cols-12 gap-2"
              >
                <input
                  type="text"
                  required
                  value={nodeName}
                  onChange={(e) => setNodeName(e.target.value)}
                  placeholder="Node Name (e.g. cpu-node-01)"
                  className="flat-input sm:col-span-3 h-9 px-2.5 rounded-md text-xs"
                />
                <input
                  type="text"
                  required
                  value={nodeHostPort}
                  onChange={(e) => setNodeHostPort(e.target.value)}
                  placeholder="Tailscale/LAN Host:Port (100.64.0.12:50052)"
                  className="flat-input sm:col-span-4 h-9 px-2.5 rounded-md font-mono text-xs"
                />
                <input
                  type="number"
                  min={1}
                  value={nodeCores}
                  onChange={(e) => setNodeCores(e.target.value)}
                  placeholder="Cores"
                  className="flat-input sm:col-span-2 h-9 px-2.5 rounded-md font-mono text-xs"
                />
                <input
                  type="number"
                  min={256}
                  value={nodeRamMb}
                  onChange={(e) => setNodeRamMb(e.target.value)}
                  placeholder="RAM MB"
                  className="flat-input sm:col-span-2 h-9 px-2.5 rounded-md font-mono text-xs"
                />
                <button
                  type="submit"
                  className="btn-teal sm:col-span-1 h-9 px-3 rounded-md text-xs"
                >
                  Add
                </button>
              </form>

              {data.swarm.nodes.length > 0 && (
                <div className="space-y-2">
                  {data.swarm.nodes.map((n) => (
                    <div
                      key={n.id}
                      className="p-2.5 rounded-md bg-[#F7F8FA] border border-[#E6E8EC] flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs"
                    >
                      <div className="font-mono break-all">
                        <strong className="text-[#1D1D1F]">{n.name}</strong> ·{" "}
                        {n.host_port} · {n.cpu_cores} cores ·{" "}
                        {(n.free_ram_mb / 1024).toFixed(1)} GB
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        <span className="font-mono text-[11px] px-2 py-0.5 rounded bg-[#FFFFFF] border border-[#E6E8EC]">
                          {n.is_online
                            ? `ONLINE (${n.latency_ms ?? 1}ms)`
                            : "OFFLINE"}
                        </span>
                        <button
                          type="button"
                          onClick={() => handleDeleteSwarmNode(n.id)}
                          className="btn-outline p-1.5 rounded text-[#B91C1C]"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Section 4: Users Directory */}
            <section className="space-y-3">
              <h2 className="claude-subheading text-base sm:text-lg text-[#1D1D1F]">
                Registered Workspaces ({data.users.length})
              </h2>

              <div className="hidden md:block flat-panel rounded-lg overflow-hidden">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-[#F7F8FA] border-b border-[#E6E8EC] text-[#6E6E73]">
                      <th className="py-2.5 px-3">User</th>
                      <th className="py-2.5 px-3">Plan</th>
                      <th className="py-2.5 px-3">Credits</th>
                      <th className="py-2.5 px-3">Use Case</th>
                      <th className="py-2.5 px-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E6E8EC]">
                    {data.users.map((u) => (
                      <tr key={u.id}>
                        <td className="py-2.5 px-3">
                          <div className="font-medium text-[#1D1D1F]">
                            {u.email}
                          </div>
                          {u.full_name && (
                            <div className="text-[#6E6E73]">{u.full_name}</div>
                          )}
                        </td>
                        <td className="py-2.5 px-3 font-mono">{u.plan_status}</td>
                        <td className="py-2.5 px-3 font-mono font-semibold">
                          {u.compute_credits}
                        </td>
                        <td className="py-2.5 px-3 text-[#6E6E73] max-w-[220px] truncate">
                          {u.build_use_case || "—"}
                        </td>
                        <td className="py-2.5 px-3 text-right">
                          <div className="inline-flex items-center gap-1.5">
                            {u.plan_status === "PENDING_APPROVAL" && (
                              <button
                                type="button"
                                onClick={() => handleApproveUser(u.id)}
                                className="btn-teal px-2.5 py-1 rounded text-xs"
                              >
                                Approve
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => handleGrantCredits(u.id, 25)}
                              className="btn-outline px-2.5 py-1 rounded font-mono text-xs"
                            >
                              +25 cr
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="md:hidden space-y-2">
                {data.users.map((u) => (
                  <div
                    key={u.id}
                    className="flat-card rounded-lg p-3 space-y-2 text-xs"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0 break-all font-medium text-[#1D1D1F]">
                        {u.email}
                      </div>
                      <span className="font-mono shrink-0">
                        {u.compute_credits} cr
                      </span>
                    </div>
                    <div className="flex items-center justify-between gap-2 pt-1 border-t border-[#E6E8EC]">
                      <span className="font-mono text-[#6E6E73]">
                        {u.plan_status}
                      </span>
                      <div className="flex items-center gap-1.5">
                        {u.plan_status === "PENDING_APPROVAL" && (
                          <button
                            type="button"
                            onClick={() => handleApproveUser(u.id)}
                            className="btn-teal px-2.5 py-1 rounded text-xs"
                          >
                            Approve
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => handleGrantCredits(u.id, 25)}
                          className="btn-outline px-2.5 py-1 rounded font-mono text-xs"
                        >
                          +25 cr
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </>
        ) : null}
      </div>
    </ConsoleShell>
  );
}
