"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  Loader2,
  MessageSquare,
  Terminal,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import ConsoleShell from "@/components/ConsoleShell";
import ProTrialModal from "@/components/ProTrialModal";
import QuotaBanner from "@/components/QuotaBanner";
import TelemetryBadge from "@/components/TelemetryBadge";
import {
  CompressedModelItem,
  PopularModel,
  PopularModelsResponse,
  QuantPreset,
  SwarmSummary,
  UserProfile,
  apiFetch,
  consumeTrialToast,
  getJwtToken,
} from "@/components/api";

interface ClusterNodeItem {
  id: number;
  name: string;
  host_port: string;
  cpu_cores: number;
  free_ram_mb: number;
  is_online: boolean;
  latency_ms: number | null;
}

const PRESET_OPTIONS: { id: QuantPreset; label: string; hint: string }[] = [
  { id: "IQ2_XS", label: "IQ2_XS", hint: "2.3-bit · ~70-80% IQ" },
  { id: "IQ3_XXS", label: "IQ3_XXS", hint: "3.1-bit · ~80-85% IQ" },
  { id: "IQ1_S", label: "IQ1_S", hint: "1.6-bit · Trillion MoE" },
  { id: "Q4_K_M", label: "Q4_K_M", hint: "4-bit · ~90-95% IQ (Balanced)" },
];

function StatusIndicator({ status }: { status: CompressedModelItem["status"] }) {
  if (status === "READY") {
    return (
      <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#1D1D1F]">
        <span className="w-2 h-2 rounded-full bg-[#0E7A4E]" />
        <span>Ready</span>
      </span>
    );
  }
  if (status === "QUEUED") {
    return (
      <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#6E6E73]">
        <span className="w-2 h-2 rounded-full bg-[#B8BEC6]" />
        <span>Queued</span>
      </span>
    );
  }
  if (status === "COMPRESSING") {
    return (
      <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#1D1D1F]">
        <Loader2 className="w-3 h-3 animate-spin text-[#1D1D1F]" />
        <span>Converting</span>
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#C92A2A]">
      <span className="w-2 h-2 rounded-full bg-[#C92A2A]" />
      <span>Failed</span>
    </span>
  );
}

export default function ModelsPage() {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [models, setModels] = useState<CompressedModelItem[]>([]);
  const [clusterNodes, setClusterNodes] = useState<ClusterNodeItem[]>([]);
  const [queueDepth, setQueueDepth] = useState<number>(0);
  const [swarmSummary, setSwarmSummary] = useState<SwarmSummary | null>(null);
  const [hfRepoId, setHfRepoId] = useState("");
  const [quantType, setQuantType] = useState<QuantPreset>("IQ2_XS");
  const [hfToken, setHfToken] = useState("");
  const [showTokenInput, setShowTokenInput] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toastMsg, setToastMsg] = useState<string | null>(null);
  const [proModalOpen, setProModalOpen] = useState(false);

  const [downloadingId, setDownloadingId] = useState<number | null>(null);
  const [exportModalModel, setExportModalModel] =
    useState<CompressedModelItem | null>(null);
  const [exportTargetRepo, setExportTargetRepo] = useState("");
  const [exportHfToken, setExportHfToken] = useState("");
  const [exportPrivate, setExportPrivate] = useState(true);
  const [exportSubmitting, setExportSubmitting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const [activeLogModelId, setActiveLogModelId] = useState<number | null>(null);
  const [logsOpen, setLogsOpen] = useState(false);
  const [logs, setLogs] = useState<string[]>([]);
  const logBoxRef = useRef<HTMLDivElement | null>(null);

  const [popularModels, setPopularModels] = useState<PopularModel[]>([]);
  const [defaultModel, setDefaultModel] = useState<{
    hf_repo_id: string;
    quant_type: QuantPreset;
  } | null>(null);

  const refreshProfile = useCallback(() => {
    apiFetch<UserProfile>("/api/auth/me")
      .then(setProfile)
      .catch(() => {});
  }, []);

  const loadPopularModels = useCallback(async () => {
    try {
      const res = await apiFetch<PopularModelsResponse>("/api/models/popular");
      setPopularModels(res.popular_models || []);
      if (res.default_model) {
        const def = res.popular_models?.find(
          (m) => m.hf_repo_id === res.default_model
        );
        setDefaultModel({
          hf_repo_id: res.default_model,
          quant_type: res.default_quant || "Q4_K_M",
        });
        // Pre-fill the form with the default model
        if (def) {
          setHfRepoId(def.hf_repo_id);
          setQuantType(def.quant_type);
        }
      }
    } catch {
      // Popular models are optional; silently fail
    }
  }, []);

  useEffect(() => {
    const t = consumeTrialToast();
    if (t) setToastMsg(t);
  }, []);

  const loadModels = useCallback(async () => {
    try {
      const res = await apiFetch<{
        models: CompressedModelItem[];
        queue_depth?: number;
        swarm_summary?: SwarmSummary;
      }>("/api/models");
      const list = res.models || [];
      setModels(list);
      setQueueDepth(res.queue_depth || 0);
      if (res.swarm_summary) setSwarmSummary(res.swarm_summary);
      apiFetch<{ nodes: ClusterNodeItem[] }>("/api/cluster/nodes")
        .then((cRes) => setClusterNodes(cRes.nodes || []))
        .catch(() => {});
      const running = list.find(
        (m) => m.status === "COMPRESSING" || m.status === "QUEUED"
      );
      if (running && activeLogModelId === null) {
        setActiveLogModelId(running.id);
        setLogsOpen(true);
      }
    } catch {
      // handled by ConsoleShell
    }
  }, [activeLogModelId]);

  useEffect(() => {
    loadModels();
    loadPopularModels();
    const poll = setInterval(loadModels, 4000);
    return () => clearInterval(poll);
  }, [loadModels, loadPopularModels]);

  useEffect(() => {
    if (!activeLogModelId) return;
    const token = getJwtToken();
    if (!token) return;

    const controller = new AbortController();
    setLogs([]);

    (async () => {
      try {
        const res = await fetch(`/api/models/${activeLogModelId}/events`, {
          headers: { Authorization: `Bearer ${token}` },
          signal: controller.signal,
        });
        if (!res.ok || !res.body) return;
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split("\n\n");
          buffer = frames.pop() || "";

          for (const frame of frames) {
            for (const line of frame.split("\n")) {
              if (!line.startsWith("data:")) continue;
              const raw = line.slice(5).trim();
              if (!raw) continue;
              try {
                const payload = JSON.parse(raw);
                if (payload.message) {
                  setLogs((prev) => [...prev.slice(-250), payload.message]);
                }
                if (payload.done || payload.type === "done") {
                  loadModels();
                }
              } catch {
                // ignore malformed SSE frame
              }
            }
          }
        }
      } catch {
        // aborted on unmount
      }
    })();

    return () => controller.abort();
  }, [activeLogModelId, loadModels]);

  useEffect(() => {
    if (logBoxRef.current) {
      logBoxRef.current.scrollTop = logBoxRef.current.scrollHeight;
    }
  }, [logs]);

  const handleCompress = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const payload: {
        hf_repo_id: string;
        quant_type: QuantPreset;
        hf_token?: string;
      } = {
        hf_repo_id: hfRepoId.trim(),
        quant_type: quantType,
      };
      if (hfToken.trim()) {
        payload.hf_token = hfToken.trim();
      }
      const res = await apiFetch<{
        model: CompressedModelItem;
        compute_credits?: number;
      }>("/api/models/compress", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setHfToken("");
      if (res?.model?.id) {
        setActiveLogModelId(res.model.id);
        setLogsOpen(true);
      }
      refreshProfile();
      await loadModels();
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to start conversion"
      );
      refreshProfile();
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeleteModel = async (id: number) => {
    setError(null);
    try {
      await apiFetch(`/api/models/${id}`, { method: "DELETE" });
      if (activeLogModelId === id) {
        setActiveLogModelId(null);
        setLogsOpen(false);
      }
      await loadModels();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to delete model");
    }
  };

  const handleDownloadGguf = async (m: CompressedModelItem) => {
    setError(null);
    setDownloadingId(m.id);
    try {
      const ticketRes = await apiFetch<{
        download_url: string;
        filename: string;
      }>(`/api/models/${m.id}/download-ticket`, { method: "POST" });
      const a = document.createElement("a");
      a.href = ticketRes.download_url;
      a.download = ticketRes.filename || `${m.quant_type}.gguf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to download .gguf file"
      );
    } finally {
      setDownloadingId(null);
    }
  };

  const openExportModal = (m: CompressedModelItem) => {
    const baseSlug = (m.hf_repo_id.split("/")[1] || "model").replace(
      /[^A-Za-z0-9._-]/g,
      "-"
    );
    setExportModalModel(m);
    setExportTargetRepo(`your-username/${baseSlug}-${m.quant_type}-GGUF`);
    setExportHfToken("");
    setExportPrivate(true);
    setExportError(null);
  };

  const handleExportToHf = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!exportModalModel) return;
    setExportError(null);
    setExportSubmitting(true);
    try {
      const res = await apiFetch<{
        status: string;
        repo_id: string;
        hub_url: string;
      }>(`/api/models/${exportModalModel.id}/export-hf`, {
        method: "POST",
        body: JSON.stringify({
          target_repo_id: exportTargetRepo.trim(),
          hf_token: exportHfToken.trim(),
          private: exportPrivate,
        }),
      });
      setExportHfToken("");
      setExportModalModel(null);
      setToastMsg(`Published GGUF to ${res.hub_url}`);
    } catch (err: unknown) {
      setExportError(
        err instanceof Error ? err.message : "Hugging Face upload failed."
      );
    } finally {
      setExportSubmitting(false);
    }
  };

  const activeJob = models.find((m) => m.id === activeLogModelId) || null;
  const creditsBlocked =
    profile !== null &&
    !profile.is_admin &&
    (profile.compute_credits ?? 0) <= 0;
  const activePresetMeta = PRESET_OPTIONS.find((p) => p.id === quantType);

  return (
    <ConsoleShell
      activeTab="models"
      profile={profile}
      onProfileLoaded={setProfile}
    >
      <div className="space-y-8">
        {/* Page Header */}
        <div className="flex flex-col sm:flex-row sm:items-baseline justify-between gap-2 pb-5 border-b border-[#E6E8EC]">
          <div>
            <h1 className="text-[24px] font-semibold tracking-[-0.024em] text-[#1D1D1F]">
              Models
            </h1>
            <p className="text-[13.5px] text-[#6E6E73] mt-1">
              Convert Hugging Face repositories into quantized GGUF artifacts and serve them over{" "}
              <code className="font-mono text-xs text-[#1D1D1F]">/v1</code>.
            </p>
          </div>
          <span className="text-xs font-mono text-[#6E6E73] zg-tabular">
            {swarmSummary && swarmSummary.online_nodes > 0
              ? `${swarmSummary.online_nodes} RPC node (${(
                  swarmSummary.free_ram_mb / 1024
                ).toFixed(1)} GB) · Queue ${queueDepth}`
              : `Queue ${queueDepth}`}
          </span>
        </div>

        {toastMsg && (
          <div
            role="status"
            className="rounded-lg bg-[#F5F5F7] border border-[#E6E8EC] px-4 py-3 flex items-center justify-between gap-3"
          >
            <div className="flex items-center gap-2.5 text-[13px] text-[#1D1D1F]">
              <Check className="w-4 h-4 text-[#0E7A4E] shrink-0" />
              <span>{toastMsg}</span>
            </div>
            <button
              type="button"
              onClick={() => setToastMsg(null)}
              aria-label="Dismiss"
              className="text-[#6E6E73] hover:text-[#1D1D1F]"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        )}

        {/* Real-time Telemetry Badges (Module 5) */}
        <TelemetryBadge className="mb-2" />

        <QuotaBanner
          profile={profile}
          onOpenProModal={() => setProModalOpen(true)}
          onUpdated={refreshProfile}
        />

        {/* Popular Models Quick-Select */}
        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-[15px] font-semibold text-[#1D1D1F]">
              Popular Models
            </h2>
            <span className="text-xs text-[#6E6E73]">
              One-click compress & deploy
            </span>
          </div>
          {popularModels.length > 0 ? (
            <div className="zg-card rounded-xl p-4 sm:p-5 space-y-3">
              <div className="flex items-center gap-2 sm:flex-col sm:items-start">
                <span className="text-[11px] font-medium text-[#6E6E73] uppercase tracking-wider">
                  Default: {defaultModel?.hf_repo_id || "Qwen/Qwen2.5-Coder-3B-Instruct"}
                </span>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                {popularModels.map((m) => (
                  <button
                    key={m.hf_repo_id}
                    type="button"
                    onClick={() => {
                      setHfRepoId(m.hf_repo_id);
                      setQuantType(m.quant_type);
                    }}
                    className={`zg-card p-3 sm:p-4 rounded-lg border transition-all hover:border-[#0066CC] hover:bg-[#F5F5F7] cursor-pointer ${
                      m.is_default
                        ? "border-[#0066CC] bg-[#F0F7FF]"
                        : "border-[#EDF0F4]"
                    }`}
                  >
                    <div className="flex items-start justify-between mb-1.5">
                      <span className="font-medium text-[#1D1D1F] text-sm">
                        {m.label}
                      </span>
                      {m.is_default && (
                        <span className="text-[10px] px-2 py-0.5 rounded bg-[#0066CC] text-white font-medium">
                          DEFAULT
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] text-[#6E6E73] font-mono mb-1.5">
                      {m.hf_repo_id}
                    </div>
                    <div className="grid grid-cols-3 gap-2 text-[10px] text-[#425466] mb-2">
                      <div>
                        <div className="text-[#6E6E73]">Params</div>
                        <div>{m.params_b}B</div>
                      </div>
                      <div>
                        <div className="text-[#6E6E73]">RAM</div>
                        <div>{m.estimated_ram_gb} GB</div>
                      </div>
                      <div>
                        <div className="text-[#6E6E73]">IQ</div>
                        <div>{m.iq_retention_pct}%</div>
                      </div>
                    </div>
                    <p className="text-[10px] text-[#6E6E73]">{m.hint}</p>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="rounded-xl bg-[#F5F5F7] border border-[#E6E8EC] p-4 text-center text-[13px] text-[#6E6E73]">
              Loading popular models…
            </div>
          )}
        </section>

        {/* Conversion Card */}
        <section>
          <form
            onSubmit={handleCompress}
            className="zg-card rounded-xl p-5 sm:p-6 space-y-5"
          >
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-end">
              <div className="lg:col-span-6 space-y-1.5">
                <label
                  htmlFor="hf-repo-id"
                  className="block text-[13px] font-medium text-[#1D1D1F]"
                >
                  Hugging Face repository
                </label>
                <input
                  id="hf-repo-id"
                  type="text"
                  required
                  value={hfRepoId}
                  onChange={(e) => setHfRepoId(e.target.value)}
                  placeholder="org/model-name"
                  className="flat-input w-full h-10 px-3 rounded-lg font-mono text-[13px]"
                />
              </div>

              <div className="lg:col-span-4 space-y-1.5">
                <div className="flex items-baseline justify-between">
                  <label
                    htmlFor="quant-select"
                    className="block text-[13px] font-medium text-[#1D1D1F]"
                  >
                    Quantization
                  </label>
                  <span className="text-[11px] text-[#6E6E73]">
                    {activePresetMeta?.hint}
                  </span>
                </div>
                <select
                  id="quant-select"
                  value={quantType}
                  onChange={(e) => setQuantType(e.target.value as QuantPreset)}
                  className="sr-only"
                >
                  {PRESET_OPTIONS.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label}
                    </option>
                  ))}
                </select>
                <div className="zg-segmented w-full grid grid-cols-4">
                  {PRESET_OPTIONS.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => setQuantType(p.id)}
                      className={`zg-segment font-mono text-center !px-1 ${
                        quantType === p.id ? "zg-segment-active" : ""
                      }`}
                    >
                      {p.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="lg:col-span-2">
                <button
                  type="submit"
                  disabled={submitting || creditsBlocked}
                  className="btn-primary w-full h-10 px-4 rounded-lg text-[13.5px] inline-flex items-center justify-center gap-2"
                >
                  {submitting && <Loader2 className="w-4 h-4 animate-spin" />}
                  <span>{submitting ? "Starting..." : "Convert"}</span>
                </button>
              </div>
            </div>

            {/* Secondary Controls: Optional Gated Token */}
            <div className="flex flex-wrap items-center justify-end gap-3 pt-1 text-xs text-[#6E6E73]">
              <button
                type="button"
                onClick={() => setShowTokenInput((v) => !v)}
                className="text-[#0066CC] hover:underline font-medium"
              >
                {showTokenInput
                  ? "Hide access token"
                  : "Use access token for gated model"}
              </button>
            </div>

            {showTokenInput && (
              <div className="pt-2 border-t border-[#E6E8EC] space-y-1.5">
                <label
                  htmlFor="hf-token"
                  className="block text-xs font-medium text-[#425466]"
                >
                  Hugging Face read token{" "}
                  <span className="font-normal text-[#6E6E73]">
                    (held in memory for this download only; never stored)
                  </span>
                </label>
                <input
                  id="hf-token"
                  name="hf_token"
                  type="password"
                  autoComplete="off"
                  value={hfToken}
                  onChange={(e) => setHfToken(e.target.value)}
                  placeholder="hf_..."
                  className="flat-input w-full h-9 px-3 rounded-lg font-mono text-xs"
                />
              </div>
            )}

            {error && (
              <div
                role="alert"
                className="p-3 rounded-lg bg-[#FFF5F5] border border-[#FFC9C9] text-xs text-[#C92A2A] flex items-start gap-2"
              >
                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                <span className="break-words">{error}</span>
              </div>
            )}

            {/* Build Output Console */}
            {activeLogModelId !== null && (
              <div className="rounded-lg overflow-hidden border border-[#1E2630] bg-[#0F1419] text-[#E2E8F0]">
                <button
                  type="button"
                  onClick={() => setLogsOpen((prev) => !prev)}
                  className="w-full px-3.5 py-2.5 flex items-center justify-between text-xs bg-[#161D24] text-[#F8FAFC]"
                >
                  <span className="inline-flex items-center gap-2 font-mono truncate">
                    <Terminal className="w-3.5 h-3.5 shrink-0 text-[#94A3B8]" />
                    <span className="truncate">
                      Build #{activeLogModelId}
                      {activeJob
                        ? ` · ${activeJob.hf_repo_id} (${activeJob.status})`
                        : ""}
                    </span>
                  </span>
                  {logsOpen ? (
                    <ChevronUp className="w-4 h-4 shrink-0 text-[#94A3B8]" />
                  ) : (
                    <ChevronDown className="w-4 h-4 shrink-0 text-[#94A3B8]" />
                  )}
                </button>
                {logsOpen && (
                  <div
                    ref={logBoxRef}
                    className="p-3.5 h-48 overflow-y-auto font-mono text-xs leading-relaxed text-[#CBD5E1] space-y-1"
                  >
                    {logs.length === 0 ? (
                      <div className="text-[#64748B]">
                        Waiting for worker output...
                      </div>
                    ) : (
                      logs.map((line, idx) => (
                        <div key={idx} className="whitespace-pre-wrap break-all">
                          {line}
                        </div>
                      ))
                    )}
                  </div>
                )}
              </div>
            )}
          </form>
        </section>

        {/* Models Ledger */}
        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-[15px] font-semibold text-[#1D1D1F]">
              Converted artifacts
            </h2>
            <span className="text-xs text-[#6E6E73] zg-tabular">
              {models.length} {models.length === 1 ? "model" : "models"}
            </span>
          </div>

          {models.length === 0 ? (
            <div className="rounded-xl bg-[#F5F5F7] border border-[#E6E8EC] p-10 text-center text-[13.5px] text-[#6E6E73]">
              No models compressed yet.
            </div>
          ) : (
            <>
              {/* Desktop Stripe Ledger Table */}
              <div className="hidden md:block zg-card rounded-xl overflow-hidden">
                <table className="w-full text-left border-collapse text-[13px] zg-tabular">
                  <thead>
                    <tr className="border-b border-[#E6E8EC] bg-[#F7F8FA] text-[11.5px] font-medium text-[#6E6E73]">
                      <th className="py-2.5 px-4">Model</th>
                      <th className="py-2.5 px-3">Format</th>
                      <th className="py-2.5 px-3">Footprint</th>
                      <th className="py-2.5 px-3">Throughput</th>
                      <th className="py-2.5 px-3">Status</th>
                      <th className="py-2.5 px-4 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#EDF0F4]">
                    {models.map((m) => (
                      <tr key={m.id} className="hover:bg-[#FAFAFC]">
                        <td className="py-3.5 px-4">
                          <div className="font-medium text-[#1D1D1F]">
                            {m.hf_repo_id}
                          </div>
                          <div className="font-mono text-[11.5px] text-[#6E6E73] mt-0.5">
                            {m.openai_model_id}
                          </div>
                          {m.status === "FAILED" && m.error_log && (
                            <div className="text-xs text-[#C92A2A] mt-1">
                              {m.error_log}
                            </div>
                          )}
                        </td>
                        <td className="py-3.5 px-3 font-mono text-xs text-[#1D1D1F]">
                          {m.quant_type}
                        </td>
                        <td className="py-3.5 px-3 font-mono text-xs text-[#425466]">
                          {m.original_size_mb && m.compressed_size_mb
                            ? `${m.original_size_mb.toFixed(0)} → ${m.compressed_size_mb.toFixed(0)} MB`
                            : "—"}
                        </td>
                        <td className="py-3.5 px-3 font-mono text-xs text-[#1D1D1F]">
                          {m.tokens_per_sec && m.tokens_per_sec > 0
                            ? `${m.tokens_per_sec.toFixed(1)} tok/s`
                            : "—"}
                        </td>
                        <td className="py-3.5 px-3">
                          <StatusIndicator status={m.status} />
                        </td>
                        <td className="py-3.5 px-4 text-right">
                          <div className="inline-flex items-center gap-1.5 whitespace-nowrap">
                            <button
                              type="button"
                              onClick={() => {
                                setActiveLogModelId(m.id);
                                setLogsOpen(true);
                              }}
                              className="btn-outline px-2.5 py-1 rounded-md text-xs"
                            >
                              Logs
                            </button>
                            {m.status === "READY" && (
                              <>
                                <button
                                  type="button"
                                  disabled={downloadingId === m.id}
                                  onClick={() => handleDownloadGguf(m)}
                                  title="Download .gguf"
                                  className="btn-outline inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs"
                                >
                                  {downloadingId === m.id ? (
                                    <Loader2 className="w-3 h-3 animate-spin" />
                                  ) : (
                                    <Download className="w-3 h-3" />
                                  )}
                                  <span>.gguf</span>
                                </button>
                                <button
                                  type="button"
                                  onClick={() => openExportModal(m)}
                                  title="Push to Hugging Face Hub"
                                  className="btn-outline inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs"
                                >
                                  <UploadCloud className="w-3 h-3 shrink-0" />
                                  <span>Hub</span>
                                </button>
                                <Link
                                  href={`/playground/?model=${encodeURIComponent(
                                    m.openai_model_id
                                  )}`}
                                  className="btn-primary inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs"
                                >
                                  <MessageSquare className="w-3 h-3 shrink-0" />
                                  <span>Chat</span>
                                </Link>
                              </>
                            )}
                            {m.status !== "COMPRESSING" &&
                              m.status !== "QUEUED" && (
                                <button
                                  type="button"
                                  onClick={() => handleDeleteModel(m.id)}
                                  title="Delete artifact"
                                  className="btn-outline p-1.5 rounded-md text-[#6E6E73] hover:text-[#C92A2A]"
                                >
                                  <Trash2 className="w-3.5 h-3.5" />
                                </button>
                              )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Mobile Stacked Cards */}
              <div className="md:hidden space-y-3">
                {models.map((m) => (
                  <div
                    key={m.id}
                    className="zg-card rounded-xl p-4 space-y-3 zg-tabular"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="text-sm font-medium text-[#1D1D1F] break-all">
                          {m.hf_repo_id}
                        </div>
                        <div className="font-mono text-[11px] text-[#6E6E73] break-all mt-0.5">
                          {m.openai_model_id}
                        </div>
                      </div>
                      <StatusIndicator status={m.status} />
                    </div>

                    <div className="grid grid-cols-3 gap-2 pt-2.5 border-t border-[#EDF0F4] font-mono text-xs">
                      <div>
                        <div className="text-[10px] text-[#6E6E73]">Format</div>
                        <div className="text-[#1D1D1F]">{m.quant_type}</div>
                      </div>
                      <div>
                        <div className="text-[10px] text-[#6E6E73]">Size</div>
                        <div className="text-[#1D1D1F]">
                          {m.compressed_size_mb
                            ? `${m.compressed_size_mb.toFixed(0)} MB`
                            : "—"}
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-[#6E6E73]">Speed</div>
                        <div className="text-[#1D1D1F]">
                          {m.tokens_per_sec && m.tokens_per_sec > 0
                            ? `${m.tokens_per_sec.toFixed(1)} t/s`
                            : "—"}
                        </div>
                      </div>
                    </div>

                    {m.status === "FAILED" && m.error_log && (
                      <div className="text-xs text-[#C92A2A]">
                        {m.error_log}
                      </div>
                    )}

                    <div className="flex flex-wrap items-center justify-end gap-1.5 pt-1">
                      <button
                        type="button"
                        onClick={() => {
                          setActiveLogModelId(m.id);
                          setLogsOpen(true);
                        }}
                        className="btn-outline px-2.5 py-1.5 rounded-md text-xs"
                      >
                        Logs
                      </button>
                      {m.status === "READY" && (
                        <>
                          <button
                            type="button"
                            disabled={downloadingId === m.id}
                            onClick={() => handleDownloadGguf(m)}
                            className="btn-outline inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md text-xs"
                          >
                            <Download className="w-3.5 h-3.5" />
                            <span>.gguf</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => openExportModal(m)}
                            className="btn-outline inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md text-xs"
                          >
                            <UploadCloud className="w-3.5 h-3.5" />
                            <span>Hub</span>
                          </button>
                          <Link
                            href={`/playground/?model=${encodeURIComponent(
                              m.openai_model_id
                            )}`}
                            className="btn-primary inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs"
                          >
                            <MessageSquare className="w-3.5 h-3.5" />
                            <span>Chat</span>
                          </Link>
                        </>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </section>

        {/* Cluster Nodes Ledger (GET /api/cluster/nodes) */}
        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-[15px] font-semibold text-[#1D1D1F]">
              Cluster nodes
            </h2>
            <span className="text-xs text-[#6E6E73] zg-tabular">
              {clusterNodes.length}{" "}
              {clusterNodes.length === 1 ? "node" : "nodes"}
            </span>
          </div>

          {clusterNodes.length === 0 ? (
            <div className="rounded-xl bg-[#F5F5F7] border border-[#E6E8EC] p-8 text-center text-[13.5px] text-[#6E6E73]">
              No cluster nodes connected yet.
            </div>
          ) : (
            <div className="zg-card rounded-xl overflow-hidden">
              <table className="w-full text-left border-collapse text-[13px] zg-tabular">
                <thead>
                  <tr className="border-b border-[#E6E8EC] bg-[#F7F8FA] text-[11.5px] font-medium text-[#6E6E73]">
                    <th className="py-2.5 px-4">Node</th>
                    <th className="py-2.5 px-3">Cores</th>
                    <th className="py-2.5 px-3">Free RAM</th>
                    <th className="py-2.5 px-4 text-right">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#EDF0F4]">
                  {clusterNodes.map((n) => (
                    <tr key={n.id} className="hover:bg-[#FAFAFC]">
                      <td className="py-3 px-4 font-mono text-xs text-[#1D1D1F]">
                        {n.name}
                      </td>
                      <td className="py-3 px-3 font-mono text-xs text-[#425466]">
                        {n.cpu_cores}
                      </td>
                      <td className="py-3 px-3 font-mono text-xs text-[#425466]">
                        {(n.free_ram_mb / 1024).toFixed(1)} GB
                      </td>
                      <td className="py-3 px-4 text-right font-mono text-xs text-[#1D1D1F]">
                        {n.is_online ? "Online" : "Offline"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      {/* Hugging Face Hub Export Sheet */}
      {exportModalModel && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 bg-[#1D1D1F]/35 flex items-center justify-center p-4"
        >
          <div className="w-full max-w-[420px] zg-sheet rounded-xl p-6 space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-[16px] font-semibold text-[#1D1D1F]">
                  Publish to Hugging Face Hub
                </h3>
                <p className="text-xs text-[#6E6E73] font-mono mt-0.5">
                  {exportModalModel.openai_model_id}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setExportModalModel(null)}
                aria-label="Close"
                className="p-1 rounded-md text-[#6E6E73] hover:text-[#1D1D1F] hover:bg-[#F5F5F7]"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {exportError && (
              <div className="p-2.5 rounded-lg bg-[#FFF5F5] border border-[#FFC9C9] text-xs text-[#C92A2A]">
                {exportError}
              </div>
            )}

            <form onSubmit={handleExportToHf} className="space-y-3.5">
              <div className="space-y-1">
                <label className="block text-xs font-medium text-[#425466]">
                  Destination repository
                </label>
                <input
                  type="text"
                  required
                  value={exportTargetRepo}
                  onChange={(e) => setExportTargetRepo(e.target.value)}
                  placeholder="username/model-GGUF"
                  className="flat-input w-full h-9 px-3 rounded-lg font-mono text-xs"
                />
              </div>

              <div className="space-y-1">
                <label className="block text-xs font-medium text-[#425466]">
                  Write token
                </label>
                <input
                  type="password"
                  required
                  value={exportHfToken}
                  onChange={(e) => setExportHfToken(e.target.value)}
                  placeholder="hf_..."
                  className="flat-input w-full h-9 px-3 rounded-lg font-mono text-xs"
                />
                <p className="text-[11px] text-[#6E6E73]">
                  Used in memory for this upload only and never stored.
                </p>
              </div>

              <label className="flex items-center gap-2 text-xs text-[#1D1D1F] cursor-pointer">
                <input
                  type="checkbox"
                  checked={exportPrivate}
                  onChange={(e) => setExportPrivate(e.target.checked)}
                  className="rounded border-[#D2D6DC] accent-[#1D1D1F]"
                />
                <span>Private repository</span>
              </label>

              <div className="flex items-center justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setExportModalModel(null)}
                  className="btn-outline h-9 px-3.5 rounded-lg text-xs"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={exportSubmitting}
                  className="btn-primary h-9 px-4 rounded-lg text-xs inline-flex items-center gap-1.5"
                >
                  {exportSubmitting ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <UploadCloud className="w-3.5 h-3.5" />
                  )}
                  <span>{exportSubmitting ? "Uploading..." : "Publish"}</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <ProTrialModal
        open={proModalOpen}
        onClose={() => setProModalOpen(false)}
        existingProfile={profile}
        onActivated={refreshProfile}
      />
    </ConsoleShell>
  );
}
