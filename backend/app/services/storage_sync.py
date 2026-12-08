"""
ZeroGPU Cloudflare R2 / S3-Compatible Object Storage Sync (/backend/app/services/storage_sync.py)
- Zero external SDK bloat: uses pure-Python AWS Signature V4 (HMAC-SHA256) + httpx streaming.
- Automatically backs up quantized `.gguf` files to Cloudflare R2 / S3 when configured,
  and transparently restores `.gguf` artifacts on stateless container restarts.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx

from ..config import settings


def is_r2_configured() -> bool:
    return bool(
        settings.R2_ENDPOINT_URL.strip()
        and settings.R2_ACCESS_KEY_ID.strip()
        and settings.R2_SECRET_ACCESS_KEY.strip()
        and settings.R2_BUCKET_NAME.strip()
    )


def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _signing_key(secret_key: str, date_stamp: str, region: str, service: str = "s3") -> bytes:
    k_date = _sign(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _sign(k_date, region)
    k_service = _sign(k_region, service)
    return _sign(k_service, "aws4_request")


def _build_s3_v4_headers(
    method: str,
    full_url: str,
    region: str,
    access_key: str,
    secret_key: str,
    payload_hash: str = "UNSIGNED-PAYLOAD",
) -> dict[str, str]:
    parsed = urlparse(full_url)
    host = parsed.netloc
    canonical_uri = quote(parsed.path or "/", safe="/-_.~")
    now = dt.datetime.now(dt.timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    canonical_headers = (
        f"host:{host}\n"
        f"x-amz-content-sha256:{payload_hash}\n"
        f"x-amz-date:{amz_date}\n"
    )
    signed_headers = "host;x-amz-content-sha256;x-amz-date"
    canonical_request = "\n".join(
        [
            method.upper(),
            canonical_uri,
            "",
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )

    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    sig_key = _signing_key(secret_key, date_stamp, region, "s3")
    signature = hmac.new(
        sig_key, string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    auth_header = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return {
        "Host": host,
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_hash,
        "Authorization": auth_header,
    }


def build_r2_object_key(user_id: int, filename: str) -> str:
    safe_name = Path(filename).name
    return f"models/{int(user_id)}/{safe_name}"


def _object_url(object_key: str) -> str:
    endpoint = settings.R2_ENDPOINT_URL.strip().rstrip("/")
    bucket = settings.R2_BUCKET_NAME.strip().strip("/")
    clean_key = object_key.lstrip("/")
    return f"{endpoint}/{bucket}/{clean_key}"


def upload_gguf_to_r2(local_path: str | Path, user_id: int) -> bool:
    """Stream-upload a local .gguf file to Cloudflare R2 / S3 if configured."""
    if not is_r2_configured():
        return False
    p = Path(local_path)
    if not p.exists() or not p.is_file():
        return False

    obj_key = build_r2_object_key(user_id, p.name)
    url = _object_url(obj_key)
    headers = _build_s3_v4_headers(
        "PUT",
        url,
        settings.R2_REGION.strip() or "auto",
        settings.R2_ACCESS_KEY_ID.strip(),
        settings.R2_SECRET_ACCESS_KEY.strip(),
    )
    headers["Content-Length"] = str(p.stat().st_size)
    headers["Content-Type"] = "application/octet-stream"

    def _file_stream():
        with p.open("rb") as fh:
            while True:
                chunk = fh.read(4 * 1024 * 1024)
                if not chunk:
                    break
                yield chunk

    try:
        with httpx.Client(timeout=600.0) as client:
            resp = client.put(url, content=_file_stream(), headers=headers)
            return resp.status_code in (200, 201, 204)
    except Exception as exc:
        print(f"[ZeroGPU R2 Sync] Upload warning: {exc}", flush=True)
        return False


def ensure_local_gguf_from_r2(local_path: str | Path, user_id: int) -> bool:
    """Ensure local_path exists on disk; if missing after stateless container restart, stream from R2."""
    p = Path(local_path)
    if p.exists() and p.is_file() and p.stat().st_size > 0:
        return True
    if not is_r2_configured():
        return False

    obj_key = build_r2_object_key(user_id, p.name)
    url = _object_url(obj_key)
    headers = _build_s3_v4_headers(
        "GET",
        url,
        settings.R2_REGION.strip() or "auto",
        settings.R2_ACCESS_KEY_ID.strip(),
        settings.R2_SECRET_ACCESS_KEY.strip(),
    )
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = p.with_suffix(p.suffix + ".part")
    try:
        with httpx.Client(timeout=600.0) as client:
            with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code != 200:
                    return False
                with tmp_path.open("wb") as out:
                    for chunk in resp.iter_bytes(4 * 1024 * 1024):
                        out.write(chunk)
        tmp_path.replace(p)
        return True
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        print(f"[ZeroGPU R2 Sync] Restore warning: {exc}", flush=True)
        return False


def delete_gguf_from_r2(local_path: str | Path, user_id: int) -> bool:
    if not is_r2_configured():
        return False
    p = Path(local_path)
    obj_key = build_r2_object_key(user_id, p.name)
    url = _object_url(obj_key)
    headers = _build_s3_v4_headers(
        "DELETE",
        url,
        settings.R2_REGION.strip() or "auto",
        settings.R2_ACCESS_KEY_ID.strip(),
        settings.R2_SECRET_ACCESS_KEY.strip(),
    )
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.delete(url, headers=headers)
            return resp.status_code in (200, 202, 204, 404)
    except Exception:
        return False
