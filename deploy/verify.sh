#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${ZEROGPU_URL:-http://127.0.0.1:7860}"
echo "=================================================================="
echo " ZeroGPU Autonomous End-to-End Verification Suite (${BASE_URL})"
echo "=================================================================="

# 1. Verify Unified Port 7860 Reverse Proxy + All Static Frontend Routes
echo "[1/7] Checking Next.js 14 Frontend routes & Nginx reverse proxy on :7860..."
for route in "/" "/auth/login/" "/auth/signup/" "/dashboard/" "/playground/" "/keys/" "/billing/"; do
    code=$(curl -s -o /dev/null -w "%{http_code}" "${BASE_URL}${route}")
    if [ "${code}" != "200" ]; then
        echo "FAIL: Route ${route} returned HTTP ${code}"
        exit 1
    fi
    echo "  ✓ GET ${route} -> HTTP ${code}"
done

# 2. Verify Health & SQLite WAL Mode + Compiled C++ Binaries
echo "[2/7] Checking /api/health, SQLite WAL mode, and llama.cpp SIMD binaries..."
HEALTH_JSON=$(curl -fsS "${BASE_URL}/api/health")
echo "${HEALTH_JSON}" | python3 -c "
import json, sys
d = json.load(sys.stdin)
assert d['status'] == 'ok', d
assert d['sqlite_journal_mode'].lower() == 'wal', f'Expected WAL mode, got {d}'
assert 'llama-quantize' in d['engine_binaries'], d
assert 'llama-bench' in d['engine_binaries'], d
print('  ✓ SQLite journal_mode =', d['sqlite_journal_mode'])
print('  ✓ Host CPU kernels    =', ', '.join(d['cpu_profile'].get('kernels', [])))
print('  ✓ LRU Cache capacity  =', d['lru_cache_capacity'])
"

# 3. Real User Signup, bcrypt Login, JWT & zg_live_ API Key Provisioning
RUN_ID="$(date +%s)"
TEST_EMAIL="founder_${RUN_ID}@zerogpu.ai"
TEST_PASS="ZeroGPU_Prod_2026!"
echo "[3/7] Testing real Signup, bcrypt Login, JWT & zg_live_ API key (${TEST_EMAIL})..."

SIGNUP_RES=$(curl -fsS -X POST "${BASE_URL}/api/auth/signup" \
    -H "Content-Type: application/json" \
    -d "{\"email\":\"${TEST_EMAIL}\",\"password\":\"${TEST_PASS}\"}")

JWT_TOKEN=$(echo "${SIGNUP_RES}" | python3 -c "import json,sys; print(json.load(sys.stdin)['access_token'])")
API_KEY=$(echo "${SIGNUP_RES}" | python3 -c "import json,sys; k=json.load(sys.stdin)['api_key']; assert k.startswith('zg_live_'), k; print(k)")
echo "  ✓ Provisioned API Key prefix: ${API_KEY:0:16}..."

LOGIN_RES=$(curl -fsS -X POST "${BASE_URL}/api/auth/login" \
    -H "Content-Type: application/json" \
    -d "{\"email\":\"${TEST_EMAIL}\",\"password\":\"${TEST_PASS}\"}")
echo "${LOGIN_RES}" | python3 -c "import json,sys; d=json.load(sys.stdin); assert d['access_token']; print('  ✓ bcrypt Login verified for user_id =', d['user_id'])"

ME_BEFORE=$(curl -fsS "${BASE_URL}/api/auth/me" -H "Authorization: Bearer ${JWT_TOKEN}")
TOKENS_START=$(echo "${ME_BEFORE}" | python3 -c "import json,sys; t=json.load(sys.stdin)['free_daily_tokens_remaining']; assert t == 100000, t; print(t)")
echo "  ✓ Starter daily free token quota = ${TOKENS_START}"

# 4. Real Hugging Face Download -> convert_hf_to_gguf.py -> llama-quantize (Q4_K_M) -> llama-bench via SSE
echo "[4/7] Compressing Qwen/Qwen2.5-0.5B-Instruct (Q4_K_M) & streaming real SSE logs..."
COMP_Q4=$(curl -fsS -X POST "${BASE_URL}/api/models/compress" \
    -H "Authorization: Bearer ${JWT_TOKEN}" \
    -H "Content-Type: application/json" \
    -d '{"hf_repo_id":"Qwen/Qwen2.5-0.5B-Instruct","quant_type":"Q4_K_M"}')

MODEL_ID_Q4=$(echo "${COMP_Q4}" | python3 -c "import json,sys; print(json.load(sys.stdin)['model']['id'])")
echo "  ✓ Dispatched Q4_K_M compression job #${MODEL_ID_Q4}; consuming live SSE stream..."

python3 - "${BASE_URL}" "${MODEL_ID_Q4}" "${JWT_TOKEN}" <<'PYEOF'
import json, sys, urllib.request

base, mid, token = sys.argv[1], sys.argv[2], sys.argv[3]
url = f"{base}/api/models/{mid}/events?token={token}"
req = urllib.request.Request(url)
line_count = 0
final_status = None
with urllib.request.urlopen(req, timeout=600) as resp:
    for raw in resp:
        s = raw.decode("utf-8", errors="replace").strip()
        if not s.startswith("data:"):
            continue
        evt = json.loads(s[5:].strip())
        if evt.get("type") == "log":
            line_count += 1
            msg = evt.get("message", "")
            if any(tag in msg for tag in ("[1/5]", "[2/5]", "[3/5]", "[4/5]", "[5/5]", "SUCCESS", "ERROR")):
                print("    SSE:", msg, flush=True)
        elif evt.get("type") == "done":
            final_status = evt.get("status")
            model_info = evt.get("model", {})
            print(f"  ✓ SSE stream completed ({line_count} real log frames) -> status={final_status}", flush=True)
            assert final_status == "READY", f"Compression failed: {evt}"
            assert model_info.get("compressed_size_mb", 0) > 0, model_info
            assert model_info.get("tokens_per_sec", 0) > 0, model_info
            print(f"  ✓ Size: {model_info['original_size_mb']} MB -> {model_info['compressed_size_mb']} MB | Speed: {model_info['tokens_per_sec']} tok/s", flush=True)
            break
PYEOF

# 5. Also verify IQ3_XS preset (including real llama-imatrix calibration!)
echo "[5/7] Compressing HuggingFaceTB/SmolLM2-135M-Instruct (IQ3_XS + llama-imatrix)..."
COMP_IQ3=$(curl -fsS -X POST "${BASE_URL}/api/models/compress" \
    -H "Authorization: Bearer ${JWT_TOKEN}" \
    -H "Content-Type: application/json" \
    -d '{"hf_repo_id":"HuggingFaceTB/SmolLM2-135M-Instruct","quant_type":"IQ3_XS"}')
MODEL_ID_IQ3=$(echo "${COMP_IQ3}" | python3 -c "import json,sys; print(json.load(sys.stdin)['model']['id'])")

python3 - "${BASE_URL}" "${MODEL_ID_IQ3}" "${JWT_TOKEN}" <<'PYEOF'
import json, sys, urllib.request

base, mid, token = sys.argv[1], sys.argv[2], sys.argv[3]
url = f"{base}/api/models/{mid}/events?token={token}"
with urllib.request.urlopen(url, timeout=600) as resp:
    for raw in resp:
        s = raw.decode("utf-8", errors="replace").strip()
        if not s.startswith("data:"):
            continue
        evt = json.loads(s[5:].strip())
        if evt.get("type") == "log":
            msg = evt.get("message", "")
            if any(tag in msg for tag in ("[1/5]", "[3/5]", "[4/5]", "[5/5]", "SUCCESS", "ERROR")):
                print("    SSE:", msg, flush=True)
        elif evt.get("type") == "done":
            assert evt.get("status") == "READY", f"IQ3_XS failed: {evt}"
            m = evt.get("model", {})
            print(f"  ✓ IQ3_XS READY: {m['original_size_mb']} MB -> {m['compressed_size_mb']} MB | {m['tokens_per_sec']} tok/s", flush=True)
            break
PYEOF

# 6. Verify OpenAI-Compatible /v1/models + /v1/chat/completions (stream=false & stream=true + LRU hot-swap)
echo "[6/7] Verifying OpenAI /v1/models and /v1/chat/completions (sync + SSE stream + LRU hot-swap)..."
V1_MODELS=$(curl -fsS "${BASE_URL}/v1/models" -H "Authorization: Bearer ${API_KEY}")
echo "${V1_MODELS}" | python3 -c "
import json, sys
d = json.load(sys.stdin)
assert d['object'] == 'list' and len(d['data']) >= 2, d
print('  ✓ GET /v1/models returned:', [m['id'] for m in d['data']])
"

SYNC_CHAT=$(curl -fsS -X POST "${BASE_URL}/v1/chat/completions" \
    -H "Authorization: Bearer ${API_KEY}" \
    -H "Content-Type: application/json" \
    -d '{
      "model": "Qwen/Qwen2.5-0.5B-Instruct:Q4_K_M",
      "messages": [{"role": "user", "content": "Reply with the exact word PONG and one short sentence."}],
      "temperature": 0.2,
      "max_tokens": 40,
      "stream": false
    }')
echo "${SYNC_CHAT}" | python3 -c "
import json, sys
d = json.load(sys.stdin)
txt = d['choices'][0]['message']['content'].strip()
assert len(txt) > 0, d
assert d['usage']['total_tokens'] > 0, d
print('  ✓ Sync Qwen2.5 Q4_K_M output:', repr(txt[:90]))
print('  ✓ Telemetry:', d['x_zerogpu'])
"

# Stream=true test on second model (also tests LRU RAM eviction + hot-swap!)
python3 - "${BASE_URL}" "${API_KEY}" <<'PYEOF'
import json, sys, urllib.request

base, api_key = sys.argv[1], sys.argv[2]
payload = json.dumps({
    "model": "HuggingFaceTB/SmolLM2-135M-Instruct:IQ3_XS",
    "messages": [{"role": "user", "content": "Say hello from ZeroGPU CPU inference in one sentence."}],
    "temperature": 0.3,
    "max_tokens": 40,
    "stream": True,
}).encode("utf-8")

req = urllib.request.Request(
    f"{base}/v1/chat/completions",
    data=payload,
    headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    method="POST",
)
chunks = []
saw_done = False
with urllib.request.urlopen(req, timeout=120) as resp:
    for raw in resp:
        line = raw.decode("utf-8").strip()
        if not line.startswith("data:"):
            continue
        body = line[5:].strip()
        if body == "[DONE]":
            saw_done = True
            break
        obj = json.loads(body)
        delta = (obj.get("choices") or [{}])[0].get("delta", {}).get("content")
        if delta:
            chunks.append(delta)

joined = "".join(chunks).strip()
assert saw_done and len(joined) > 0, f"Stream incomplete: saw_done={saw_done}, text={joined!r}"
print("  ✓ Streaming IQ3_XS output (after LRU hot-swap):", repr(joined[:90]))
PYEOF

# 7. Verify Token Metering & Cryptographic Stripe/Razorpay Webhook Signatures
echo "[7/7] Verifying token deduction and Stripe/Razorpay webhook HMAC verification..."
BILLING_AFTER=$(curl -fsS "${BASE_URL}/api/billing/summary" -H "Authorization: Bearer ${JWT_TOKEN}")
echo "${BILLING_AFTER}" | python3 -c "
import json, sys
b = json.load(sys.stdin)
assert len(b['usage_logs']) == 2, b['usage_logs']
assert b['free_daily_tokens_remaining'] < 100000, b
print('  ✓ UsageLogs recorded =', len(b['usage_logs']), '| Remaining free tokens =', b['free_daily_tokens_remaining'])
"

# Unit-verify real Stripe & Razorpay webhook signature verification + idempotency in-process, then clean up test user
PYTHONPATH=/home/user/backend python3 - "${RUN_ID}" <<'PYEOF'
import hashlib, hmac, json, sys, time
from fastapi.testclient import TestClient
from app.main import app
from app.config import settings
from app.database import SessionLocal
from app.models import User

run_id = sys.argv[1]
prev_enable_payments = settings.ENABLE_PAYMENTS
settings.ENABLE_PAYMENTS = True
settings.STRIPE_WEBHOOK_SECRET = "whsec_live_test_secret_zerogpu_12345"
settings.RAZORPAY_WEBHOOK_SECRET = "rzp_whsec_live_test_zerogpu_67890"

db = SessionLocal()
user = db.query(User).order_by(User.id.desc()).first()
uid = user.id
bal_before = user.credit_balance_usd
db.close()

client = TestClient(app)

# 1) Invalid Stripe signature must be rejected with HTTP 400
bad_res = client.post("/api/webhooks/stripe", content=b"{}", headers={"Stripe-Signature": "t=1,v1=deadbeef"})
assert bad_res.status_code == 400, bad_res.text

# 2) Valid signed Stripe checkout.session.completed event + idempotency replay check
stripe_payload = json.dumps({
    "id": f"evt_zg_stripe_{run_id}",
    "object": "event",
    "type": "checkout.session.completed",
    "data": {
        "object": {
            "id": f"cs_live_zg_verify_{run_id}",
            "amount_total": 1000,
            "metadata": {"user_id": str(uid), "amount_usd": "10.0"},
        }
    },
})
ts = int(time.time())
signed_payload = f"{ts}.{stripe_payload}"
sig = hmac.new(settings.STRIPE_WEBHOOK_SECRET.encode(), signed_payload.encode(), hashlib.sha256).hexdigest()
stripe_hdr = f"t={ts},v1={sig}"

ok1 = client.post("/api/webhooks/stripe", content=stripe_payload.encode(), headers={"Stripe-Signature": stripe_hdr})
assert ok1.status_code == 200 and ok1.json()["status"] == "credited", ok1.text
ok1_replay = client.post("/api/webhooks/stripe", content=stripe_payload.encode(), headers={"Stripe-Signature": stripe_hdr})
assert ok1_replay.status_code == 200 and ok1_replay.json()["status"] == "idempotent_ok", ok1_replay.text

# 3) Valid signed Razorpay order.paid HMAC-SHA256 webhook + idempotency replay check
rzp_payload = json.dumps({
    "event": "order.paid",
    "payload": {
        "order": {
            "entity": {
                "id": f"order_zg_verify_{run_id}",
                "amount": 422500,
                "notes": {"user_id": str(uid), "amount_usd": "50.0"},
            }
        }
    },
}).encode()
rzp_sig = hmac.new(settings.RAZORPAY_WEBHOOK_SECRET.encode(), rzp_payload, hashlib.sha256).hexdigest()
ok2 = client.post("/api/webhooks/razorpay", content=rzp_payload, headers={"X-Razorpay-Signature": rzp_sig})
assert ok2.status_code == 200 and ok2.json()["status"] == "credited", ok2.text
ok2_replay = client.post("/api/webhooks/razorpay", content=rzp_payload, headers={"X-Razorpay-Signature": rzp_sig})
assert ok2_replay.status_code == 200 and ok2_replay.json()["status"] == "idempotent_ok", ok2_replay.text

db = SessionLocal()
user_after = db.query(User).filter(User.id == uid).first()
expected = round(bal_before + 10.0 + 50.0, 4)
assert round(user_after.credit_balance_usd, 4) == expected, (user_after.credit_balance_usd, expected)
db.close()
settings.ENABLE_PAYMENTS = prev_enable_payments
print(f"  ✓ Stripe & Razorpay HMAC webhooks + replay idempotency verified ($10 + $50 -> ${user_after.credit_balance_usd:.2f})")
PYEOF

# Verify +50,000 Beta Tokens, Security Guards (401/400), Clean Deletion & JWT Logout Revocation
UNAUTH_CODE=$(curl -s -o /dev/null -w "%{http_code}" "${BASE_URL}/v1/models")
[ "${UNAUTH_CODE}" = "401" ] || { echo "FAIL: /v1/models unauth returned ${UNAUTH_CODE}"; exit 1; }
echo "  ✓ Unauthenticated /v1/models properly guarded (HTTP 401)"

BAD_REPO_CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST "${BASE_URL}/api/models/compress" \
    -H "Authorization: Bearer ${JWT_TOKEN}" \
    -H "Content-Type: application/json" \
    -d '{"hf_repo_id":"invalid_repo_without_slash","quant_type":"Q4_K_M"}')
[ "${BAD_REPO_CODE}" = "400" ] || { echo "FAIL: malformed repo returned ${BAD_REPO_CODE}"; exit 1; }
echo "  ✓ Malformed Hugging Face Repo ID properly rejected (HTTP 400)"

BETA_RES=$(curl -fsS -X POST "${BASE_URL}/api/billing/beta-tokens" -H "Authorization: Bearer ${JWT_TOKEN}")
echo "${BETA_RES}" | python3 -c "import json,sys; d=json.load(sys.stdin); assert d['added_tokens']==50000; print('  ✓ Beta token grant verified (+50,000 ->', d['free_daily_tokens_remaining'], 'tokens)')"

# Clean up test models & temporary test user so disk & SQLite stay clean
curl -fsS -X DELETE "${BASE_URL}/api/models/${MODEL_ID_Q4}" -H "Authorization: Bearer ${JWT_TOKEN}" >/dev/null
curl -fsS -X DELETE "${BASE_URL}/api/models/${MODEL_ID_IQ3}" -H "Authorization: Bearer ${JWT_TOKEN}" >/dev/null
curl -fsS -X POST "${BASE_URL}/api/auth/logout" -H "Authorization: Bearer ${JWT_TOKEN}" >/dev/null
POST_LOGOUT_CODE=$(curl -s -o /dev/null -w "%{http_code}" "${BASE_URL}/api/auth/me" -H "Authorization: Bearer ${JWT_TOKEN}")
[ "${POST_LOGOUT_CODE}" = "401" ] || { echo "FAIL: revoked JWT still accepted (${POST_LOGOUT_CODE})"; exit 1; }
echo "  ✓ Model deletion & JWT logout revocation verified (HTTP 401)"

PYTHONPATH=/home/user/backend python3 - "${TEST_EMAIL}" <<'PYEOF'
import sys
from app.database import SessionLocal
from app.models import ApiKey, PaymentTransaction, UsageLog, User

email = sys.argv[1]
db = SessionLocal()
u = db.query(User).filter(User.email == email).first()
if u:
    db.query(UsageLog).filter(UsageLog.user_id == u.id).delete()
    db.query(PaymentTransaction).filter(PaymentTransaction.user_id == u.id).delete()
    db.query(ApiKey).filter(ApiKey.user_id == u.id).delete()
    db.delete(u)
    db.commit()
db.close()
PYEOF

echo "=================================================================="
echo " ALL END-TO-END VERIFICATION CHECKS PASSED WITH ZERO ERRORS!"
echo "=================================================================="
