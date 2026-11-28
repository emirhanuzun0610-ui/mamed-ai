"""Mamed proaktif ajan onay kuyruğu REST API uç noktaları."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from openjarvis.tools.approval_store import (
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_EXECUTED,
    STATUS_EXPIRED,
    STATUS_PENDING,
    ApprovalStore,
    PendingAction,
)

try:
    from fastapi import APIRouter, HTTPException
except ImportError:
    raise ImportError("Onay uç noktaları için fastapi paketi gereklidir.")

logger = logging.getLogger(__name__)

router = APIRouter()

# ProactiveAgent ile aynı SQLite dosyasını paylaşan tekil depo (WAL modu güvenli)
_store: Optional[ApprovalStore] = None

_RISK_TIER_LABELS_TR: Dict[str, str] = {
    "trivial": "Çok Düşük",
    "low": "Düşük",
    "medium": "Orta",
    "high": "Yüksek",
}

_STATUS_LABELS_TR: Dict[str, str] = {
    STATUS_PENDING: "Onay bekliyor",
    STATUS_APPROVED: "Onaylandı",
    STATUS_DENIED: "Reddedildi",
    STATUS_EXPIRED: "Süresi doldu",
    STATUS_EXECUTED: "Uygulandı",
}

_ACTION_TYPE_LABELS_TR: Dict[str, str] = {
    "email_delete": "e-posta silme işlemi",
    "email_archive": "e-posta arşivleme işlemi",
    "email_send": "e-posta gönderme işlemi",
    "sms_send": "SMS gönderme işlemi",
    "sms_draft_reply": "SMS yanıt taslağı oluşturma işlemi",
    "calendar_create": "takvim etkinliği oluşturma işlemi",
    "calendar_accept": "takvim davetini kabul etme işlemi",
    "calendar_decline": "takvim davetini reddetme işlemi",
    "file_write": "dosya yazma işlemi",
    "file_delete": "dosya silme işlemi",
}


def _get_store() -> ApprovalStore:
    global _store
    if _store is None:
        _store = ApprovalStore()
    return _store


def _resolve_tool_name(action: PendingAction, payload: Dict[str, Any], action_type: str) -> str:
    for key in ("tool_name", "tool"):
        candidate = payload.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return action_type or "mamed_islem"


def _fallback_description_tr(action_type: str, tool_name: str) -> str:
    label = _ACTION_TYPE_LABELS_TR.get(action_type) or _ACTION_TYPE_LABELS_TR.get(tool_name)
    if label:
        return f"Mamed, {label} için onayını bekliyor."
    if tool_name and tool_name != "mamed_islem":
        return f"Mamed, '{tool_name}' aracı için onayını bekliyor."
    return "Mamed, bu işlem için onayını bekliyor."


def _serialize(action: PendingAction) -> Dict[str, Any]:
    payload = dict(action.payload) if isinstance(action.payload, dict) else {}
    action_type = (action.action_type or "").strip() or "mamed_islem"
    tool_name = _resolve_tool_name(action, payload, action_type)
    raw_description = (action.description or "").strip()
    description = raw_description or _fallback_description_tr(action_type, tool_name)
    risk_tier = (action.tier or "").strip().lower() or "medium"
    status = (action.status or "").strip() or STATUS_PENDING
    created_at = (action.created_at or "").strip() or datetime.now(timezone.utc).isoformat()
    expires_at = (action.expires_at or "").strip()
    permission_key = (action.permission_key or "").strip() or f"{action_type}:genel"

    return {
        "id": (action.id or "").strip(),
        "action_type": action_type,
        "tool_name": tool_name,
        "description": description,
        "payload": payload,
        "permission_key": permission_key,
        "tier": risk_tier,
        "risk_tier": risk_tier,
        "risk_tier_label": _RISK_TIER_LABELS_TR.get(risk_tier, "Orta"),
        "status": status,
        "status_label": _STATUS_LABELS_TR.get(status, "Onay bekliyor"),
        "created_at": created_at,
        "expires_at": expires_at,
    }


def _decide_action(
    action_id: str,
    target_status: str,
    *,
    status_label: str,
    success_message: str,
    log_verb: str,
) -> Dict[str, Any]:
    clean_id = (action_id or "").strip()
    if not clean_id:
        raise HTTPException(status_code=400, detail="Mamed onay kimliği boş olamaz.")

    store = _get_store()
    store.expire_stale()
    action = store.get_action(clean_id)
    if action is None:
        raise HTTPException(status_code=404, detail=f"Mamed onay kaydı bulunamadı: {clean_id}")
    if action.status == STATUS_EXPIRED:
        raise HTTPException(status_code=409, detail="Bu Mamed onay isteğinin süresi dolmuş.")
    if action.status not in (STATUS_PENDING, target_status):
        raise HTTPException(
            status_code=409,
            detail="Bu Mamed onay isteği için daha önce karar verilmiş.",
        )

    if action.status == STATUS_PENDING:
        store.update_status(clean_id, target_status)
    logger.info("Mamed onay işlemi arayüz üzerinden %s: %s", log_verb, clean_id)
    return {
        "status": target_status,
        "status_label": status_label,
        "id": clean_id,
        "assistant_name": "Mamed",
        "message": success_message,
    }


@router.get("/v1/approvals/pending")
async def list_pending_approvals() -> Dict[str, Any]:
    """Bekleyen Mamed onay isteklerini döndürür."""
    store = _get_store()
    store.expire_stale()
    actions = store.list_pending()
    count = len(actions)
    return {
        "actions": [_serialize(a) for a in actions],
        "count": count,
        "assistant_name": "Mamed",
        "message": (
            f"Mamed için {count} adet bekleyen onay isteği var."
            if count > 0
            else "Mamed için bekleyen onay isteği bulunmuyor."
        ),
    }


@router.post("/v1/approvals/{action_id}/approve")
async def approve_action(action_id: str) -> Dict[str, Any]:
    """Belirtilen Mamed onay isteğini onaylar."""
    return _decide_action(
        action_id,
        STATUS_APPROVED,
        status_label="Onaylandı",
        success_message="Mamed işlemi onaylandı.",
        log_verb="onaylandı",
    )


@router.post("/v1/approvals/{action_id}/deny")
async def deny_action(action_id: str) -> Dict[str, Any]:
    """Belirtilen Mamed onay isteğini reddeder."""
    return _decide_action(
        action_id,
        STATUS_DENIED,
        status_label="Reddedildi",
        success_message="Mamed işlemi reddedildi.",
        log_verb="reddedildi",
    )


__all__ = ["router"]
