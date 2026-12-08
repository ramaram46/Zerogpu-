"use client";

import React, { useCallback, useEffect, useState } from "react";
import ConsoleShell from "@/components/ConsoleShell";
import {
  ApiKeyItem,
  CompressedModelItem,
  UserProfile,
  apiFetch,
  getStoredApiKey,
  setStoredApiKey,
} from "@/components/api";
import { Check, Copy, Loader2, Plus } from "lucide-react";

export default function ApiKeysPage() {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [keys, setKeys] = useState<ApiKeyItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [keyName, setKeyName] = useState("");
  const [newPlainKey, setNewPlainKey] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState(false);
  const [copiedCode, setCopiedCode] = useState(false);
  const [codeTab, setCodeTab] = useState<"curl" | "python">("python");
  const [error, setError] = useState<string | null>(null);
  const [originUrl, setOriginUrl] = useState("http://localhost:7860");
  const [exampleModel, setExampleModel] = useState(
    "Qwen/Qwen2.5-0.5B-Instruct:Q4_K_M"
  );

  const loadKeys = useCallback(() => {
    Promise.all([
      apiFetch<{ api_keys: ApiKeyItem[] }>("/api/auth/api-keys"),
      apiFetch<{ models: CompressedModelItem[] }>("/api/models"),
    ])
      .then(([keyRes, modelRes]) => {
        setKeys(keyRes.api_keys || []);
        const ready = (modelRes.models || []).find((m) => m.status === "READY");
        if (ready) {
          setExampleModel(ready.openai_model_id);
        }
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (typeof window !== "undefined") {
      setOriginUrl(window.location.origin);
    }
    loadKeys();
  }, [loadKeys]);

  const handleCreateKey = async (e?: React.FormEvent) => {
    e?.preventDefault();
    setError(null);
    setCreating(true);
    try {
      const res = await apiFetch<{ api_key: string }>("/api/auth/api-keys", {
        method: "POST",
        body: JSON.stringify({ name: keyName.trim() || "secret-key" }),
      });
      setKeyName("");
      setNewPlainKey(res.api_key);
      setStoredApiKey(res.api_key);
      loadKeys();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not create API key.");
    } finally {
      setCreating(false);
    }
  };

  const handleRevoke = async (id: number) => {
    setError(null);
    try {
      await apiFetch(`/api/auth/api-keys/${id}`, { method: "DELETE" });
      loadKeys();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not revoke API key.");
    }
  };

  const activeSecretForSnippet =
    newPlainKey || getStoredApiKey() || "zg_live_...";

  const snippets = {
    python: `from openai import OpenAI

client = OpenAI(
    base_url="${originUrl}/v1",
    api_key="${activeSecretForSnippet}",
)

res = client.chat.completions.create(
    model="${exampleModel}",
    messages=[{"role": "user", "content": "Summarize quantized inference."}],
)
print(res.choices[0].message.content)`,
    curl: `curl "${originUrl}/v1/chat/completions" \\
  -H "Content-Type: application/json" \\
  -H "Authorization: Bearer ${activeSecretForSnippet}" \\
  -d '{
    "model": "${exampleModel}",
    "messages": [{"role": "user", "content": "Summarize quantized inference."}]
  }'`,
  };

  return (
    <ConsoleShell
      activeTab="keys"
      profile={profile}
      onProfileLoaded={setProfile}
    >
      <div className="space-y-8">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-5 border-b border-[#E6E8EC]">
          <div>
            <h1 className="text-[24px] font-semibold tracking-[-0.024em] text-[#1D1D1F]">
              API keys
            </h1>
            <p className="text-[13.5px] text-[#6E6E73] mt-1">
              Bearer tokens for authenticating requests to{" "}
              <code className="font-mono text-xs text-[#1D1D1F]">/v1/models</code>{" "}
              and{" "}
              <code className="font-mono text-xs text-[#1D1D1F]">
                /v1/chat/completions
              </code>
              .
            </p>
          </div>

          <form onSubmit={handleCreateKey} className="flex items-center gap-2 shrink-0">
            <input
              type="text"
              value={keyName}
              onChange={(e) => setKeyName(e.target.value)}
              placeholder="Key name (optional)"
              className="flat-input h-9 px-3 rounded-lg text-xs w-40 sm:w-44"
            />
            <button
              type="submit"
              disabled={creating}
              className="btn-primary h-9 px-3.5 rounded-lg text-xs inline-flex items-center gap-1.5 shrink-0"
            >
              {creating ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Plus className="w-3.5 h-3.5" />
              )}
              <span>Create secret key</span>
            </button>
          </form>
        </div>

        {error && (
          <div className="p-3 rounded-lg bg-[#FFF5F5] border border-[#FFC9C9] text-xs text-[#C92A2A]">
            {error}
          </div>
        )}

        {/* Newly Created Key Callout */}
        {newPlainKey && (
          <div className="rounded-xl bg-[#F5F5F7] border border-[#D2D6DC] p-4 space-y-2.5">
            <div className="text-[13px] font-medium text-[#1D1D1F]">
              Save your new secret key — it will not be shown again.
            </div>
            <div className="flex items-center justify-between gap-2 p-2.5 rounded-lg bg-[#FFFFFF] border border-[#E6E8EC]">
              <code className="font-mono text-xs text-[#1D1D1F] break-all">
                {newPlainKey}
              </code>
              <button
                type="button"
                onClick={async () => {
                  await navigator.clipboard.writeText(newPlainKey);
                  setCopiedKey(true);
                  setTimeout(() => setCopiedKey(false), 1800);
                }}
                className="btn-outline px-2.5 py-1.5 rounded-md text-xs inline-flex items-center gap-1 shrink-0"
              >
                {copiedKey ? (
                  <>
                    <Check className="w-3.5 h-3.5 text-[#0E7A4E]" />
                    <span>Copied</span>
                  </>
                ) : (
                  <>
                    <Copy className="w-3.5 h-3.5" />
                    <span>Copy</span>
                  </>
                )}
              </button>
            </div>
          </div>
        )}

        {/* Keys Ledger */}
        <section className="space-y-3">
          <h2 className="text-[15px] font-semibold text-[#1D1D1F]">
            Active keys
          </h2>

          {loading ? (
            <div className="zg-card rounded-xl p-8 flex items-center justify-center gap-2 text-xs text-[#6E6E73]">
              <Loader2 className="w-4 h-4 animate-spin text-[#1D1D1F]" />
              <span>Loading keys...</span>
            </div>
          ) : keys.length === 0 ? (
            <div className="rounded-xl bg-[#F5F5F7] border border-[#E6E8EC] p-8 text-center text-[13.5px] text-[#6E6E73]">
              No active keys. Create a secret key above to call the API.
            </div>
          ) : (
            <div className="zg-card rounded-xl overflow-hidden">
              <table className="w-full text-left border-collapse text-[13px] zg-tabular">
                <thead>
                  <tr className="border-b border-[#E6E8EC] bg-[#F7F8FA] text-[11.5px] font-medium text-[#6E6E73]">
                    <th className="py-2.5 px-4">Name</th>
                    <th className="py-2.5 px-3">Token prefix</th>
                    <th className="py-2.5 px-3 hidden sm:table-cell">Created</th>
                    <th className="py-2.5 px-4 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#EDF0F4]">
                  {keys.map((k) => (
                    <tr key={k.id} className="hover:bg-[#FAFAFC]">
                      <td className="py-3 px-4 font-medium text-[#1D1D1F]">
                        {k.name}
                      </td>
                      <td className="py-3 px-3 font-mono text-xs text-[#425466]">
                        {k.key_prefix}••••••••
                      </td>
                      <td className="py-3 px-3 text-xs text-[#6E6E73] hidden sm:table-cell">
                        {k.created_at
                          ? new Date(k.created_at).toLocaleDateString()
                          : "—"}
                      </td>
                      <td className="py-3 px-4 text-right">
                        <button
                          type="button"
                          onClick={() => handleRevoke(k.id)}
                          className="btn-outline px-2.5 py-1 rounded-md text-xs text-[#C92A2A]"
                        >
                          Revoke
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* Quickstart Snippet */}
        <section className="space-y-3">
          <h2 className="text-[15px] font-semibold text-[#1D1D1F]">
            Quickstart
          </h2>
          <div className="rounded-xl bg-[#0F1419] border border-[#1E2630] overflow-hidden">
            <div className="px-4 py-2.5 border-b border-[#1E2630] flex items-center justify-between">
              <div className="flex items-center gap-1">
                {(["python", "curl"] as const).map((tab) => (
                  <button
                    key={tab}
                    type="button"
                    onClick={() => setCodeTab(tab)}
                    className={`px-2.5 py-1 rounded-md text-xs font-medium ${
                      codeTab === tab
                        ? "bg-[#1E2630] text-[#FFFFFF]"
                        : "text-[#94A3B8] hover:text-[#FFFFFF]"
                    }`}
                  >
                    {tab === "python" ? "Python" : "cURL"}
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={async () => {
                  await navigator.clipboard.writeText(snippets[codeTab]);
                  setCopiedCode(true);
                  setTimeout(() => setCopiedCode(false), 1800);
                }}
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
            <pre className="p-4 sm:p-5 overflow-x-auto font-mono text-xs leading-[1.7] text-[#E2E8F0]">
              {snippets[codeTab]}
            </pre>
          </div>
        </section>
      </div>
    </ConsoleShell>
  );
}
