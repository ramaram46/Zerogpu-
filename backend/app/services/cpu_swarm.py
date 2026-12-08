"""
ZeroGPU Distributed Pure-CPU Swarm Manager (/backend/app/services/cpu_swarm.py)
- Registers and health-probes pure-CPU `ggml-rpc-server` (`rpc-server`) nodes.
- Aggregates total distributed CPU cores and free RAM across online swarm nodes.
- Orchestrates pure-CPU `llama-server --mmap --rpc host1:50052,...` when a large model
  (70B up to 1T–2T MoE) exceeds single-node container RAM.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

import httpx
from sqlalchemy.orm import Session

from ..config import settings
from ..models import CpuSwarmNode

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.benchmarker import ensure_engine_binaries  # noqa: E402

_HOST_PORT_RE = re.compile(r"^[A-Za-z0-9.-]{1,120}:([0-9]{2,5})$")
_TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _is_private_mesh_or_lan_ip(ip_str: str) -> bool:
    addr = ipaddress.ip_address(ip_str)
    if (
        addr.is_loopback
        or addr.is_unspecified
        or addr.is_multicast
        or addr.is_link_local
    ):
        return False
    if addr.is_private:
        return True
    if isinstance(addr, ipaddress.IPv4Address) and addr in _TAILSCALE_CGNAT:
        return True
    return False


def validate_rpc_host_port(raw_host_port: str) -> str:
    cleaned = (raw_host_port or "").strip()
    m = _HOST_PORT_RE.match(cleaned)
    if not m:
        raise ValueError("Invalid Host:Port format. Example: 100.64.1.12:50052 or 10.0.0.12:50052")
    port = int(m.group(1))
    if port < 1024 or port > 65535:
        raise ValueError("RPC port must be between 1024 and 65535.")
    host = cleaned.rsplit(":", 1)[0]
    lower_h = host.lower()
    if (
        host.startswith("-")
        or ".." in host
        or lower_h in ("0.0.0.0", "localhost", "localhost.localdomain", "metadata", "metadata.google.internal")
    ):
        raise ValueError("SSRF protection: loopback and metadata RPC hostnames are forbidden.")

    # Block loopback (127.0.0.0/8, ::1) and cloud metadata/link-local (169.254.0.0/16, fe80::/10)
    try:
        parsed_ip = ipaddress.ip_address(host)
        if (
            parsed_ip.is_loopback
            or parsed_ip.is_link_local
            or parsed_ip.is_unspecified
            or parsed_ip.is_multicast
        ):
            raise ValueError(
                f"SSRF protection: loopback and metadata IP ranges ({parsed_ip}) are forbidden for RPC registration."
            )
        if not settings.ALLOW_PUBLIC_RPC_NODES and not _is_private_mesh_or_lan_ip(host):
            raise ValueError(
                "Unencrypted public WAN IP rejected for ggml-rpc-server. Use a Tailscale (100.x.y.z), WireGuard, or private LAN IP (10.x / 172.16-31.x / 192.168.x)."
            )
    except ValueError as exc:
        if "Unencrypted public" in str(exc) or "SSRF protection" in str(exc):
            raise
        # Hostname provided instead of literal IP: allow .internal / .local / .ts.net / .lan unless ALLOW_PUBLIC_RPC_NODES=True
        if not settings.ALLOW_PUBLIC_RPC_NODES and not lower_h.endswith(
            (".ts.net", ".internal", ".local", ".lan")
        ):
            raise ValueError(
                "Public hostname rejected for ggml-rpc-server. Use a Tailscale MagicDNS (*.ts.net) or private LAN IP."
            )

    return f"{host}:{port}"


def probe_rpc_node(host_port: str, timeout_sec: float = 1.5) -> tuple[bool, Optional[float]]:
    """Perform a fast TCP connect probe to verify a pure-CPU rpc-server is reachable."""
    host, port_s = host_port.rsplit(":", 1)
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, int(port_s)), timeout=timeout_sec):
            latency = round((time.perf_counter() - t0) * 1000.0, 2)
            return True, latency
    except OSError:
        return False, None


def refresh_swarm_health(db: Session) -> list[CpuSwarmNode]:
    nodes = db.query(CpuSwarmNode).order_by(CpuSwarmNode.id.asc()).all()
    now = datetime.now(timezone.utc)
    changed = False
    for n in nodes:
        online, lat = probe_rpc_node(n.host_port)
        n.is_online = online
        n.latency_ms = lat
        n.last_checked_at = now
        changed = True
    if changed:
        db.commit()
    return nodes


def get_online_swarm_summary(db: Session) -> dict:
    """Return online RPC endpoints CSV, total free RAM MB, and total cores across online nodes."""
    nodes = db.query(CpuSwarmNode).order_by(CpuSwarmNode.id.asc()).all()
    online_nodes = [n for n in nodes if n.is_online]
    return {
        "total_nodes": len(nodes),
        "online_nodes": len(online_nodes),
        "rpc_endpoints": [n.host_port for n in online_nodes],
        "rpc_arg": ",".join(n.host_port for n in online_nodes),
        "free_ram_mb": sum(int(n.free_ram_mb or 0) for n in online_nodes),
        "total_cores": sum(int(n.cpu_cores or 0) for n in online_nodes),
    }


class DistributedRpcServerBridge:
    """Manages an on-demand local llama-server coordinator distributing layers over --rpc CPU workers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._active_model: Optional[str] = None
        self._active_rpc: Optional[str] = None
        self._port: int = 18089

    def _stop_locked(self) -> None:
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=4)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
            self._active_model = None
            self._active_rpc = None

    def ensure_running(self, model_path: str, rpc_arg: str) -> str:
        bins = ensure_engine_binaries()
        server_bin = bins.get("llama-server")
        if not server_bin or not server_bin.exists():
            raise RuntimeError("Pure-CPU llama-server binary is not installed.")

        with self._lock:
            if (
                self._proc is not None
                and self._proc.poll() is None
                and self._active_model == model_path
                and self._active_rpc == rpc_arg
            ):
                return f"http://127.0.0.1:{self._port}"

            self._stop_locked()
            threads = max(1, os.cpu_count() or 2)
            env = os.environ.copy()
            env["CUDA_VISIBLE_DEVICES"] = ""
            cmd = [
                str(server_bin),
                "--model",
                model_path,
                "--rpc",
                rpc_arg,
                "-lm",
                "auto",
                "-ngl",
                "99",
                "--threads",
                str(threads),
                "--ctx-size",
                "2048",
                "--host",
                "127.0.0.1",
                "--port",
                str(self._port),
            ]
            self._proc = subprocess.Popen(
                cmd,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._active_model = model_path
            self._active_rpc = rpc_arg

            base_url = f"http://127.0.0.1:{self._port}"
            deadline = time.time() + 45.0
            while time.time() < deadline:
                if self._proc.poll() is not None:
                    self._stop_locked()
                    raise RuntimeError("Distributed CPU RPC coordinator exited during model sharding.")
                try:
                    r = httpx.get(f"{base_url}/health", timeout=1.0)
                    if r.status_code == 200:
                        return base_url
                except Exception:
                    pass
                time.sleep(0.35)

            self._stop_locked()
            raise TimeoutError("Timed out initializing distributed pure-CPU RPC model session.")

    def chat_sync(
        self,
        model_path: str,
        rpc_arg: str,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> tuple[str, float]:
        base = self.ensure_running(model_path, rpc_arg)
        t0 = time.perf_counter()
        resp = httpx.post(
            f"{base}/v1/chat/completions",
            json={
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "stream": False,
            },
            timeout=300.0,
        )
        resp.raise_for_status()
        data = resp.json()
        latency_ms = (time.perf_counter() - t0) * 1000.0
        choices = data.get("choices") or []
        content = ((choices[0].get("message") or {}).get("content") or "") if choices else ""
        return content, latency_ms

    def chat_stream(
        self,
        model_path: str,
        rpc_arg: str,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> Iterator[str]:
        base = self.ensure_running(model_path, rpc_arg)
        with httpx.stream(
            "POST",
            f"{base}/v1/chat/completions",
            json={
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "stream": True,
            },
            timeout=300.0,
        ) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if not raw or raw == "[DONE]":
                    continue
                try:
                    import json as _json
                    parsed = _json.loads(raw)
                    delta = ((parsed.get("choices") or [{}])[0].get("delta") or {}).get("content")
                    if delta:
                        yield delta
                except Exception:
                    continue


rpc_bridge = DistributedRpcServerBridge()
