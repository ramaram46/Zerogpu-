"use client";

export interface PowChallengeResponse {
  challenge: string;
  difficulty: number;
  expires_in: number;
  registration_mode: "pro_trial_open" | "approval_required" | "invite_only";
}

/**
 * Pure-JS SHA-256 fallback in case subtleCrypto is unavailable on plain HTTP LAN origins.
 */
function sha256HexFallback(ascii: string): string {
  const rightRotate = (value: number, amount: number) =>
    (value >>> amount) | (value << (32 - amount));

  const mathPow = Math.pow;
  const maxWord = mathPow(2, 32);
  let result = "";

  const words: number[] = [];
  const asciiBitLength = ascii.length * 8;

  let hash: number[] = [];
  const k: number[] = [];
  let primeCounter = 0;

  const isComposite: Record<number, number> = {};
  for (let candidate = 2; primeCounter < 64; candidate++) {
    if (!isComposite[candidate]) {
      for (let i = 0; i < 313; i += candidate) {
        isComposite[i] = candidate;
      }
      hash[primeCounter] = (mathPow(candidate, 0.5) * maxWord) | 0;
      k[primeCounter++] = (mathPow(candidate, 1 / 3) * maxWord) | 0;
    }
  }

  ascii += "\x80";
  while ((ascii.length % 64) - 56) ascii += "\x00";
  for (let i = 0; i < ascii.length; i++) {
    const j = ascii.charCodeAt(i);
    words[i >> 2] |= j << (((3 - i) % 4) * 8);
  }
  words[words.length] = (asciiBitLength / maxWord) | 0;
  words[words.length] = asciiBitLength;

  for (let j = 0; j < words.length; ) {
    const w = words.slice(j, (j += 16));
    const oldHash = hash.slice(0);

    for (let i = 0; i < 64; i++) {
      const i2 = i + j;
      const w15 = w[i - 15];
      const w2 = w[i - 2];

      const a = hash[0];
      const e = hash[4];
      const temp1 =
        hash[7] +
        (rightRotate(e, 6) ^ rightRotate(e, 11) ^ rightRotate(e, 25)) +
        ((e & hash[5]) ^ (~e & hash[6])) +
        k[i] +
        (w[i] =
          i < 16
            ? w[i]
            : (w[i - 16] +
                (rightRotate(w15, 7) ^ rightRotate(w15, 18) ^ (w15 >>> 3)) +
                w[i - 7] +
                (rightRotate(w2, 17) ^ rightRotate(w2, 19) ^ (w2 >>> 10))) |
              0);
      const temp2 =
        (rightRotate(a, 2) ^ rightRotate(a, 13) ^ rightRotate(a, 22)) +
        ((a & hash[1]) ^ (a & hash[2]) ^ (hash[1] & hash[2]));

      hash = [(temp1 + temp2) | 0].concat(hash);
      hash[4] = (hash[4] + temp1) | 0;
      hash.pop();
    }

    for (let i = 0; i < 8; i++) {
      hash[i] = (hash[i] + oldHash[i]) | 0;
    }
  }

  for (let i = 0; i < 8; i++) {
    for (let j = 3; j + 1; j--) {
      const b = (hash[i] >> (j * 8)) & 255;
      result += (b < 16 ? "0" : "") + b.toString(16);
    }
  }
  return result;
}

async function sha256Hex(message: string): Promise<string> {
  if (typeof crypto !== "undefined" && crypto.subtle) {
    const data = new TextEncoder().encode(message);
    const digest = await crypto.subtle.digest("SHA-256", data);
    const bytes = new Uint8Array(digest);
    let hex = "";
    for (let i = 0; i < bytes.length; i++) {
      hex += bytes[i].toString(16).padStart(2, "0");
    }
    return hex;
  }
  return sha256HexFallback(message);
}

/**
 * Fetches a signed Proof-of-Work challenge from GET /api/auth/challenge and solves it in browser.
 */
export async function fetchAndSolvePow(): Promise<{
  challenge: string;
  nonce: string;
  registration_mode: "pro_trial_open" | "approval_required" | "invite_only";
}> {
  const res = await fetch("/api/auth/challenge", { cache: "no-store" });
  if (!res.ok) {
    throw new Error("Could not initialize anti-bot Proof-of-Work challenge.");
  }
  const data = (await res.json()) as PowChallengeResponse;
  const targetPrefix = "0".repeat(Math.max(1, data.difficulty || 4));

  let nonce = 0;
  while (nonce < 5_000_000) {
    const candidate = String(nonce);
    const digest = await sha256Hex(`${data.challenge}:${candidate}`);
    if (digest.startsWith(targetPrefix)) {
      return {
        challenge: data.challenge,
        nonce: candidate,
        registration_mode: data.registration_mode || "pro_trial_open",
      };
    }
    nonce += 1;
    if (nonce % 1500 === 0) {
      await new Promise((r) => setTimeout(r, 0));
    }
  }
  throw new Error("Proof-of-Work verification timed out. Please try again.");
}
