"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ArrowUp, Loader2, Trash2 } from "lucide-react";
import ConsoleShell from "@/components/ConsoleShell";
import ProTrialModal from "@/components/ProTrialModal";
import QuotaBanner from "@/components/QuotaBanner";
import {
  CompressedModelItem,
  UserProfile,
  apiFetch,
  getJwtToken,
} from "@/components/api";

interface ChatTurn {
  role: "user" | "assistant";
  content: string;
  tokens?: number;
  tokPerSec?: number;
}

export default function PlaygroundPage() {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [models, setModels] = useState<CompressedModelItem[]>([]);
  const [selectedModel, setSelectedModel] = useState<string>("");
  const [messages, setMessages] = useState<ChatTurn[]>([]);
  const [prompt, setPrompt] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [proModalOpen, setProModalOpen] = useState(false);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  const refreshProfile = useCallback(() => {
    apiFetch<UserProfile>("/api/auth/me")
      .then(setProfile)
      .catch(() => {});
  }, []);

  useEffect(() => {
    const requested =
      typeof window !== "undefined"
        ? new URLSearchParams(window.location.search).get("model")
        : null;

    apiFetch<{ models: CompressedModelItem[] }>("/api/models")
      .then((res) => {
        const ready = (res.models || []).filter((m) => m.status === "READY");
        setModels(ready);
        if (
          requested &&
          ready.some((m) => m.openai_model_id === requested)
        ) {
          setSelectedModel(requested);
        } else if (ready.length > 0) {
          setSelectedModel(ready[0].openai_model_id);
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages]);

  const sendPrompt = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim() || !selectedModel || streaming) return;

    const userMessage = prompt.trim();
    setPrompt("");
    setError(null);

    const history: ChatTurn[] = [
      ...messages,
      { role: "user", content: userMessage },
    ];
    setMessages([...history, { role: "assistant", content: "" }]);
    setStreaming(true);

    const startedAt = performance.now();
    let generatedText = "";
    let approxChunks = 0;

    try {
      const token = getJwtToken();
      const res = await fetch("/v1/chat/completions", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          model: selectedModel,
          messages: history.map((m) => ({ role: m.role, content: m.content })),
          max_tokens: 256,
          temperature: 0.3,
          stream: true,
        }),
      });

      if (!res.ok || !res.body) {
        const errPayload = await res.json().catch(() => ({}));
        const detail =
          typeof errPayload?.detail === "string"
            ? errPayload.detail
            : errPayload?.detail?.error?.message ||
              errPayload?.error?.message ||
              `Inference failed (${res.status})`;
        throw new Error(detail);
      }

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
            if (!raw || raw === "[DONE]") continue;
            try {
              const parsed = JSON.parse(raw);
              if (parsed?.error?.message) {
                throw new Error(parsed.error.message);
              }
              const delta = parsed?.choices?.[0]?.delta?.content || "";
              if (delta) {
                generatedText += delta;
                approxChunks += 1;
                const elapsedSec = Math.max(
                  (performance.now() - startedAt) / 1000,
                  0.05
                );
                setMessages((prev) => {
                  const copy = [...prev];
                  copy[copy.length - 1] = {
                    role: "assistant",
                    content: generatedText,
                    tokens: approxChunks,
                    tokPerSec: Number((approxChunks / elapsedSec).toFixed(1)),
                  };
                  return copy;
                });
              }
            } catch (innerErr) {
              if (
                innerErr instanceof Error &&
                innerErr.message &&
                !innerErr.message.includes("JSON")
              ) {
                throw innerErr;
              }
            }
          }
        }
      }

      refreshProfile();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Request failed");
      setMessages(history);
      refreshProfile();
    } finally {
      setStreaming(false);
    }
  };

  const creditsBlocked =
    profile !== null &&
    !profile.is_admin &&
    (profile.compute_credits ?? 0) <= 0;

  return (
    <ConsoleShell
      activeTab="playground"
      profile={profile}
      onProfileLoaded={setProfile}
    >
      <div className="space-y-4">
        <QuotaBanner
          profile={profile}
          onOpenProModal={() => setProModalOpen(true)}
          onUpdated={refreshProfile}
        />

        <div className="h-[calc(100dvh-10.5rem)] md:h-[calc(100dvh-7.5rem)] min-h-[420px] flex flex-col gap-4">
          {/* Header Bar */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-4 border-b border-[#E6E8EC] shrink-0">
            <div>
              <h1 className="text-[22px] font-semibold tracking-[-0.022em] text-[#1D1D1F]">
                Playground
              </h1>
              <p className="text-xs text-[#6E6E73] mt-0.5">
                Interactive session against{" "}
                <code className="font-mono text-[#1D1D1F]">
                  /v1/chat/completions
                </code>
              </p>
            </div>

            <div className="flex items-center gap-2">
              {models.length > 0 ? (
                <select
                  id="playground-model"
                  aria-label="Active model"
                  value={selectedModel}
                  onChange={(e) => setSelectedModel(e.target.value)}
                  className="flat-input flat-select h-9 px-3 rounded-lg font-mono text-xs w-full sm:w-auto sm:min-w-[270px] truncate"
                >
                  {models.map((m) => (
                    <option key={m.id} value={m.openai_model_id}>
                      {m.openai_model_id}
                    </option>
                  ))}
                </select>
              ) : (
                <span className="text-xs text-[#6E6E73]">
                  No converted models —{" "}
                  <Link
                    href="/dashboard/"
                    className="text-[#0066CC] font-medium hover:underline"
                  >
                    convert a model
                  </Link>
                </span>
              )}

              {messages.length > 0 && (
                <button
                  type="button"
                  onClick={() => setMessages([])}
                  className="btn-outline h-9 inline-flex items-center gap-1.5 px-3 rounded-lg text-xs shrink-0"
                >
                  <Trash2 className="w-3.5 h-3.5 text-[#6E6E73]" />
                  <span>Clear</span>
                </button>
              )}
            </div>
          </div>

          {/* Chat Canvas */}
          <div className="zg-card rounded-xl flex-1 min-h-0 flex flex-col overflow-hidden">
            <div
              ref={scrollRef}
              className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-6 space-y-4 bg-[#FAFAFC]"
            >
              {messages.length === 0 ? (
                <div className="h-full flex flex-col items-center justify-center text-center px-4 space-y-4">
                  <div className="space-y-1">
                    <p className="text-[14.5px] font-medium text-[#1D1D1F]">
                      Test your quantized model
                    </p>
                    <p className="text-xs text-[#6E6E73]">
                      Responses stream directly from the host CPU runtime.
                    </p>
                  </div>
                  {selectedModel && !creditsBlocked && (
                    <div className="flex flex-wrap items-center justify-center gap-2 max-w-lg">
                      {[
                        "Explain memory-mapped weights in two sentences.",
                        "Write a clean binary search function in Python.",
                        "Compare 4-bit and 2-bit model quantization.",
                      ].map((suggestion) => (
                        <button
                          key={suggestion}
                          type="button"
                          onClick={() => setPrompt(suggestion)}
                          className="px-3 py-1.5 rounded-lg text-xs bg-[#FFFFFF] border border-[#E6E8EC] hover:border-[#B8BEC6] text-[#425466] hover:text-[#1D1D1F]"
                        >
                          {suggestion}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ) : (
                messages.map((turn, idx) => (
                  <div
                    key={idx}
                    className={`rounded-xl p-4 border ${
                      turn.role === "user"
                        ? "bg-[#F5F5F7] border-[#E6E8EC]"
                        : "bg-[#FFFFFF] border-[#E6E8EC]"
                    }`}
                  >
                    <div className="text-[11px] font-medium text-[#6E6E73] mb-1.5">
                      {turn.role === "user" ? "You" : selectedModel || "Model"}
                    </div>
                    <div className="text-[14px] text-[#1D1D1F] whitespace-pre-wrap leading-relaxed">
                      {turn.content ||
                        (streaming && idx === messages.length - 1 ? "…" : "")}
                    </div>
                    {turn.role === "assistant" && turn.tokens !== undefined && (
                      <div className="mt-3 pt-2 border-t border-[#EDF0F4] flex items-center gap-4 font-mono text-[11px] text-[#6E6E73] zg-tabular">
                        <span>{turn.tokens} chunks</span>
                        <span>{turn.tokPerSec ?? 0} tok/s</span>
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>

            {error && (
              <div className="px-4 py-2.5 border-t border-[#FFC9C9] bg-[#FFF5F5] text-xs text-[#C92A2A] shrink-0">
                {error}
              </div>
            )}

            <form
              onSubmit={sendPrompt}
              className="p-3 border-t border-[#E6E8EC] bg-[#FFFFFF] flex items-center gap-2 shrink-0"
            >
              <input
                type="text"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                disabled={!selectedModel || streaming || creditsBlocked}
                placeholder={
                  creditsBlocked
                    ? "0 credits remaining"
                    : selectedModel
                    ? "Send a message..."
                    : "Convert a model first to start chatting"
                }
                className="flat-input flex-1 min-w-0 h-10 px-3.5 rounded-lg"
              />
              <button
                type="submit"
                disabled={
                  !selectedModel || !prompt.trim() || streaming || creditsBlocked
                }
                className="btn-primary h-10 px-4 rounded-lg text-[13px] inline-flex items-center gap-1.5 shrink-0"
              >
                {streaming ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <ArrowUp className="w-4 h-4" />
                )}
                <span>Send</span>
              </button>
            </form>
          </div>
        </div>
      </div>

      <ProTrialModal
        open={proModalOpen}
        onClose={() => setProModalOpen(false)}
        existingProfile={profile}
        onActivated={refreshProfile}
      />
    </ConsoleShell>
  );
}
