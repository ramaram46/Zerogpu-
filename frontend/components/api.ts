"use client";

export type QuantPreset =
  | "IQ2_XS"
  | "IQ3_XXS"
  | "IQ1_S"
  | "Q4_K_M"
  | "IQ2_XXS"
  | "IQ3_XS";

export interface CpuProfile {
  architecture: string;
  cpu_model: string;
  cores: number;
  total_ram_mb?: number;
  available_ram_mb?: number;
  safe_model_ram_budget_mb?: number;
  cuda_enabled?: boolean;
  rpc_enabled?: boolean;
  kernels: string[];
}

export interface SwarmSummary {
  online_nodes: number;
  total_cores: number;
  free_ram_mb: number;
  rpc_arg: string;
}

export interface ApiKeyItem {
  id: number;
  name: string;
  key_prefix: string;
  is_active: boolean;
  created_at: string | null;
}

export interface BillingLedgerEntry {
  id: number;
  description: string;
  amount_usd: number;
  free_tokens_used: number;
  compute_credits_used: number;
  created_at: string | null;
}

export interface TelemetrySnapshot {
  tokens_per_sec: number;
  ram_saved_gb: number;
  iq_retention_pct: number;
  cloud_gpu_cost_usd: number;
  models_compressed: number;
  total_ram_saved_gb: number;
}

export interface PopularModel {
  hf_repo_id: string;
  quant_type: QuantPreset;
  label: string;
  hint: string;
  is_default: boolean;
  category: string;
  params_b: number;
  estimated_ram_gb: number;
  tokens_per_sec_est: number;
  iq_retention_pct: number;
}

export interface PopularModelsResponse {
  popular_models: PopularModel[];
  default_model: string;
  default_quant: QuantPreset;
}

export interface UserProfile {
  id: number;
  email: string;
  full_name?: string | null;
  date_of_birth?: string | null;
  is_adult_confirmed?: boolean;
  consent_version?: string | null;
  consented_at?: string | null;
  plan_status: "free" | "pro_trial" | "PENDING_APPROVAL" | string;
  compute_credits: number;
  compute_credits_max?: number;
  build_use_case?: string | null;
  trial_activated_at?: string | null;
  has_pending_credit_request?: boolean;
  registration_mode?: "pro_trial_open" | "approval_required" | "invite_only";
  is_admin?: boolean;
  credit_balance_usd: number;
  free_daily_tokens_remaining: number;
  free_daily_tokens_limit: number;
  price_per_1m_tokens: number;
  enable_payments?: boolean;
  cpu_profile: CpuProfile;
  swarm_summary?: SwarmSummary;
  api_keys: ApiKeyItem[];
}

export interface CompressedModelItem {
  id: number;
  hf_repo_id: string;
  openai_model_id: string;
  quant_type: QuantPreset;
  file_path?: string | null;
  gguf_filename?: string | null;
  original_size_mb?: number | null;
  compressed_size_mb?: number | null;
  file_size_mb?: number | null;
  size_saved_pct?: number | null;
  tokens_per_sec?: number | null;
  prompt_per_sec?: number | null;
  ram_mb?: number | null;
  cost_savings_pct?: number | null;
  status: "READY" | "COMPRESSING" | "QUEUED" | "FAILED";
  error_log?: string | null;
  created_at?: string | null;
}

const TOKEN_KEY = "zg_jwt_token";
const API_KEY_STORAGE = "zg_live_api_key";
const EMAIL_KEY = "zg_user_email";
const TOAST_KEY = "zg_trial_toast";

export function getJwtToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}

export function getStoredApiKey(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(API_KEY_STORAGE);
}

export function setStoredApiKey(key: string): void {
  if (typeof window === "undefined") return;
  localStorage.setItem(API_KEY_STORAGE, key);
}

export function getStoredEmail(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(EMAIL_KEY);
}

export function saveTrialToast(message: string): void {
  if (typeof window === "undefined") return;
  sessionStorage.setItem(TOAST_KEY, message);
}

export function consumeTrialToast(): string | null {
  if (typeof window === "undefined") return null;
  const val = sessionStorage.getItem(TOAST_KEY);
  if (val) sessionStorage.removeItem(TOAST_KEY);
  return val;
}

export function saveAuthSession(
  token: string,
  apiKey: string | null | undefined,
  email: string
): void {
  if (typeof window === "undefined") return;
  localStorage.setItem(TOKEN_KEY, token);
  if (apiKey) {
    localStorage.setItem(API_KEY_STORAGE, apiKey);
  }
  localStorage.setItem(EMAIL_KEY, email);
}

export function clearAuthSession(): void {
  if (typeof window === "undefined") return;
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(API_KEY_STORAGE);
  localStorage.removeItem(EMAIL_KEY);
}

export async function logoutSession(): Promise<void> {
  const token = getJwtToken();
  try {
    await fetch("/api/auth/logout", {
      method: "POST",
      credentials: "same-origin",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  } catch {
    // ignore network error during client logout
  }
  clearAuthSession();
}

export async function apiFetch<T = any>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const token = getJwtToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const res = await fetch(path, {
    ...options,
    credentials: "same-origin",
    headers,
  });

  if (res.status === 401) {
    clearAuthSession();
    if (
      typeof window !== "undefined" &&
      !window.location.pathname.startsWith("/auth")
    ) {
      window.location.href = "/auth/login/";
    }
    throw new Error("Session expired. Please log in again.");
  }

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail =
      typeof data?.detail === "string"
        ? data.detail
        : data?.detail?.error?.message ||
          (Array.isArray(data?.detail) ? data.detail[0]?.msg : null) ||
          `Request failed (${res.status})`;
    const err = new Error(detail) as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
  return data as T;
}
