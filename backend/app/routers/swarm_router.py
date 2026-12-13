"""
ZeroGPU Distributed Pure-CPU Swarm & Cluster Router (/backend/app/routers/swarm_router.py)
- GET /api/cluster/nodes: Real cluster node status + pooled CPU RAM summary.
- GET /api/swarm/status: Local pure-CPU usable RAM (available * 0.75) + online RPC Swarm capacity.
- Admin Swarm Node Management (/api/swarm/nodes, /api/swarm/refresh): 4-Layer Zero-Trust + SSRF-hardened.
"""

from __future__ import annotations

from datetime import datetime, timezone

import psutil
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import get_current_user, is_user_admin, require_admin_user, write_admin_audit_log
from ..database import get_db
from ..models import CpuSwarmNode, User
from ..rate_limit import get_client_ip
from ..services.cpu_swarm import (
    get_online_swarm_summary,
    probe_rpc_node,
    refresh_swarm_health,
    validate_rpc_host_port,
)

router = APIRouter(tags=["swarm"])


class RegisterSwarmNodePayload(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    host_port: str = Field(..., min_length=6, max_length=160)
    cpu_cores: int = Field(default=4, ge=1, le=1024)
    free_ram_mb: int = Field(default=8192, ge=256, le=4_194_304)


@router.get("/api/cluster/nodes")
def list_cluster_nodes(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    vm = psutil.virtual_memory()
    local_avail_mb = round(vm.available / (1024.0 * 1024.0), 1)
    local_usable_mb = round(local_avail_mb * 0.75, 1)
    summary = get_online_swarm_summary(db)
    is_admin = is_user_admin(current_user, db)
    nodes = db.query(CpuSwarmNode).order_by(CpuSwarmNode.id.asc()).all()
    return {
        "local_usable_ram_mb": local_usable_mb,
        "summary": {
            "total_nodes": summary["total_nodes"],
            "online_nodes": summary["online_nodes"],
            "free_ram_mb": summary["free_ram_mb"],
            "total_cores": summary["total_cores"],
        },
        "nodes": [
            {
                "id": n.id,
                "name": n.name,
                "host_port": n.host_port if is_admin else "private-rpc-mesh",
                "cpu_cores": n.cpu_cores,
                "free_ram_mb": n.free_ram_mb,
                "is_online": n.is_online,
                "latency_ms": n.latency_ms,
            }
            for n in nodes
        ],
    }


@router.get("/api/swarm/status")
def get_swarm_cluster_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    vm = psutil.virtual_memory()
    local_total_mb = round(vm.total / (1024.0 * 1024.0), 1)
    local_avail_mb = round(vm.available / (1024.0 * 1024.0), 1)
    local_usable_mb = round(local_avail_mb * 0.75, 1)
    summary = get_online_swarm_summary(db)
    swarm_free_mb = float(summary.get("free_ram_mb") or 0.0)
    return {
        "compute_backend": "pure-cpu-rpc-swarm",
        "local_ram": {
            "total_mb": local_total_mb,
            "available_mb": local_avail_mb,
            "usable_75pct_mb": local_usable_mb,
        },
        "swarm": {
            "total_nodes": summary["total_nodes"],
            "online_nodes": summary["online_nodes"],
            "free_ram_mb": swarm_free_mb,
            "total_cores": summary["total_cores"],
        },
        "cluster_usable_ram_mb": round(local_usable_mb + swarm_free_mb, 1),
    }


@router.get("/api/swarm/nodes")
def list_swarm_nodes(
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    nodes = db.query(CpuSwarmNode).order_by(CpuSwarmNode.id.asc()).all()
    return {
        "summary": get_online_swarm_summary(db),
        "nodes": [
            {
                "id": n.id,
                "name": n.name,
                "host_port": n.host_port,
                "cpu_cores": n.cpu_cores,
                "free_ram_mb": n.free_ram_mb,
                "is_online": n.is_online,
                "latency_ms": n.latency_ms,
            }
            for n in nodes
        ],
    }


@router.post("/api/swarm/nodes", status_code=status.HTTP_201_CREATED)
def add_swarm_node(
    payload: RegisterSwarmNodePayload,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    try:
        hp = validate_rpc_host_port(payload.host_port)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    online, latency = probe_rpc_node(hp)
    node = CpuSwarmNode(
        name=payload.name.strip(),
        host_port=hp,
        cpu_cores=payload.cpu_cores,
        free_ram_mb=payload.free_ram_mb,
        is_online=online,
        latency_ms=latency,
        last_checked_at=datetime.now(timezone.utc),
    )
    try:
        db.add(node)
        db.commit()
        db.refresh(node)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"CPU RPC Swarm node '{hp}' is already registered.",
        )

    write_admin_audit_log(
        db,
        actor_email=admin_user.email,
        action="REGISTER_SWARM_NODE",
        ip_address=get_client_ip(request),
        target_type="swarm_node",
        target_id=str(node.id),
        details=f"{hp} ({node.free_ram_mb} MB)",
    )
    return {
        "id": node.id,
        "name": node.name,
        "host_port": node.host_port,
        "cpu_cores": node.cpu_cores,
        "free_ram_mb": node.free_ram_mb,
        "is_online": node.is_online,
        "latency_ms": node.latency_ms,
    }


@router.post("/api/swarm/refresh")
def refresh_nodes(
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    nodes = refresh_swarm_health(db)
    return {
        "status": "refreshed",
        "online_nodes": sum(1 for n in nodes if n.is_online),
        "total_nodes": len(nodes),
        "summary": get_online_swarm_summary(db),
    }


@router.delete("/api/swarm/nodes/{node_id}")
def revoke_swarm_node(
    node_id: int,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    node = db.query(CpuSwarmNode).filter(CpuSwarmNode.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Swarm node not found")
    hp = node.host_port
    db.delete(node)
    db.commit()
    write_admin_audit_log(
        db,
        actor_email=admin_user.email,
        action="REVOKE_SWARM_NODE",
        ip_address=get_client_ip(request),
        target_type="swarm_node",
        target_id=str(node_id),
        details=hp,
    )
    return {"status": "deleted", "id": node_id}
