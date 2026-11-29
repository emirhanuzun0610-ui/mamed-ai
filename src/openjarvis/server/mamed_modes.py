"""Mamed görev karmaşıklık modları, kalıcı durum ve Türkçe sesli mod yönlendirmesi."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from openjarvis.core.paths import get_config_dir

ModeId = Literal["fast", "standard", "deep"]

_STATE_LOCK = threading.RLock()
_DINING_MISS_COOLDOWN: Dict[str, float] = {}
_DINING_MISS_COOLDOWN_SECONDS = 600.0

_TR_MAP = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")

_LEADING_WAKE_RE = re.compile(
    r"^(?:(?:hey|merhaba|selam|alo)(?:[,.:;!\s-]+))?"
    r"(?:mamed|memed)(?![’'a-zA-ZçğıöşüÇĞİÖŞÜ])"
    r"(?:[,.:;!\s-]+uyan(?![’'a-zA-ZçğıöşüÇĞİÖŞÜ]))?"
    r"(?:[?,.:;!\s-]+|$)",
    re.IGNORECASE,
)

_TRAILING_WAKE_RE = re.compile(
    r"(?:[,.:;!\s-]+|^)(?:mamed|memed)(?![’'a-zA-ZçğıöşüÇĞİÖŞÜ])"
    r"(?:[,.:;!\s-]+uyan(?![’'a-zA-ZçğıöşüÇĞİÖŞÜ]))?[,.:;!\s-]*$",
    re.IGNORECASE,
)

_NON_COMMAND_GUARD_RE = re.compile(
    r"\b(?:gecme|gecmeyelim|alma|almayalim|acma|acmayalim|kapatma|"
    r"istemiyorum|gecince|alinca|nedir|nasil|neden|niye|"
    r"ne\s+demek|ne\s+ise\s+yarar|farki\s+ne|hangisi)\b"
)

_POLITE_QUESTION_RE = re.compile(r"\b(?:misin|musun|misiniz|musunuz)\b")

_WAKE_ONLY_REMAINDERS = frozenset(
    {"", "buradayim", "merhaba", "selam", "hey", "hazir misin", "orada misin", "dinliyor musun"}
)

_AUTO_ROUTE_ENABLE_RE = re.compile(
    r"\b(?:otomatik|oto)\s+(?:karmasiklik\s+)?"
    r"(?:mod(?:u(?:na|nu)?|a)?|yonlendirme(?:yi|ye)?|secim(?:i|e)?)\s*"
    r"(?:ac|acar\s+misin|acabilir\s+misin|gec|gecer\s+misin|gecebilir\s+misin|gecelim|"
    r"al|alir\s+misin|alabilir\s+misin|aktif(?:\s+et)?|etkinlestir|baslat|kullan|sec|ayarla)\b"
    r"|\botomatig(?:i\s+ac|e\s+(?:gec|al))\b"
)

_AUTO_ROUTE_DISABLE_RE = re.compile(
    r"\b(?:otomatik|oto)\s+(?:karmasiklik\s+)?"
    r"(?:mod(?:u(?:nu|ndan)?|dan)?|yonlendirme(?:yi|den)?|secim(?:i|den)?)\s*"
    r"(?:kapat|kapatir\s+misin|kapatabilir\s+misin|durdur|devre\s+disi(?:\s+birak)?|"
    r"cik|iptal(?:\s+et)?|sonlandir)\b"
    r"|\botomatigi\s+(?:kapat|durdur)\b"
    r"|\bmanuel\s+mod(?:a\s+(?:gec|al|don)|u\s+ac)?\b"
)

_MODE_VOICE_SPEC: tuple[tuple[ModeId, tuple[str, ...], tuple[str, ...], str], ...] = (
    ("fast", ("hizli", "basit"), ("hizliya", "basite"), "Hızlı Mod etkinleştirildi."),
    ("standard", ("dengeli", "standart", "normal"), ("dengeliye", "standarta", "normale"), "Dengeli Mod etkinleştirildi."),
    ("deep", ("derin", "gelismis", "karmasik"), ("derine", "gelismise"), "Derin Mod etkinleştirildi."),
)

_SWITCH_INTENT_VERBS = (
    r"gec|gecer\s+misin|gecebilir\s+misin|gecelim|gecmek\s+istiyorum|"
    r"al|alir\s+misin|alabilir\s+misin|almak\s+istiyorum|"
    r"ac|acar\s+misin|acabilir\s+misin|acmak\s+istiyorum|"
    r"aktif(?:\s+et)?|etkinlestir|don|ayarla|sec|calistir"
)

_STATUS_QUESTION_RE = re.compile(r"\b(?:mi|miyim|miyiz|midir|mu|mudur)\b")

_COMPILED_MODE_PATTERNS: tuple[tuple[ModeId, re.Pattern[str], frozenset[str], str], ...] = tuple(
    (
        mode_id,
        re.compile(
            rf"\b(?:{'|'.join(keywords)})\s+mod(?:u(?:na|nu)?|a)?\s+(?:{_SWITCH_INTENT_VERBS})\b"
            rf"|\b(?:{'|'.join(datives)})\s+(?:{_SWITCH_INTENT_VERBS}|cek)\b"
            rf"|\bmod(?:u|unu)?\s+(?:{'|'.join(keywords)}|{'|'.join(datives)})\s+(?:yap|cevir|cek|ayarla|et|sec)\b"
        ),
        frozenset(f"{kw} mod" for kw in keywords),
        reply,
    )
    for mode_id, keywords, datives, reply in _MODE_VOICE_SPEC
)

_FILLER_TOKENS = frozenset({"lutfen", "simdi", "bana", "beni", "hadi", "hemen", "artik"})


def _normalize_tr(text: str) -> str:
    if not text:
        return ""
    ascii_text = text.translate(_TR_MAP).lower()
    stripped = "".join(
        ch for ch in unicodedata.normalize("NFKD", ascii_text) if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", stripped).strip()


def strip_wake_prefix(text: str) -> str:
    """Mesaj başındaki Mamed/Memed uyandırma öneklerini temizler."""
    if not text:
        return ""
    cleaned = text.strip()
    while cleaned:
        updated = _LEADING_WAKE_RE.sub("", cleaned, count=1)
        if updated == cleaned:
            break
        cleaned = updated.lstrip(" ,.:;!?-\t\r\n").strip()
    return cleaned


def is_wake_only_phrase(text: str) -> bool:
    """İfadenin yalnızca Mamed uyandırma veya karşılama cümlesi olup olmadığını döndürür."""
    if not text or not text.strip():
        return False
    stripped = strip_wake_prefix(text)
    if stripped == text.strip():
        return False
    remainder = re.sub(r"[^\w\s]", " ", _normalize_tr(stripped))
    remainder = re.sub(r"\s+", " ", remainder).strip()
    return remainder in _WAKE_ONLY_REMAINDERS


def _mode_definitions() -> Dict[ModeId, Dict[str, Any]]:
    fast_model = os.environ.get("MAMED_FAST_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
    standard_model = os.environ.get("MAMED_STANDARD_MODEL", "gemini-3.5-flash").strip() or "gemini-3.5-flash"
    deep_model = os.environ.get("MAMED_DEEP_MODEL", "gemini-3.5-flash").strip() or "gemini-3.5-flash"
    return {
        "fast": {
            "id": "fast",
            "label": "Hızlı Mod",
            "short_label": "Hızlı",
            "description": "Anlık sohbet, hızlı sorular ve basit komutlar için en düşük gecikme",
            "model": fast_model,
            "temperature": 0.5,
            "max_tokens": 1024,
            "use_tools": False,
            "color": "#10b981",
            "system_addendum": (
                "HIZLI MOD AKTİF: Kısa, doğrudan ve hızlı Türkçe yanıt ver. "
                "Gereksiz uzatma yapma."
            ),
        },
        "standard": {
            "id": "standard",
            "label": "Dengeli Mod",
            "short_label": "Dengeli",
            "description": "Günlük görevler, web araması, notlar ve dengeli hız/kalite",
            "model": standard_model,
            "temperature": 0.7,
            "max_tokens": 4096,
            "use_tools": True,
            "color": "#0ea5e9",
            "system_addendum": (
                "DENGELİ MOD AKTİF: Net, faydalı ve doğal Türkçe yanıt ver; "
                "gerektiğinde mevcut araçları kullan."
            ),
        },
        "deep": {
            "id": "deep",
            "label": "Derin Mod",
            "short_label": "Derin",
            "description": "Karmaşık mühendislik, araştırma, çok adımlı analiz ve sıkı doğrulama",
            "model": deep_model,
            "temperature": 0.3,
            "max_tokens": 8192,
            "use_tools": True,
            "color": "#a855f7",
            "system_addendum": (
                "DERİN / GELİŞMİŞ MOD AKTİF: Adım adım derinlemesine düşün, "
                "varsayımları ve kenar durumları titizlikle doğrula, kapsamlı ve "
                "yapılandırılmış Türkçe yanıt üret."
            ),
        },
    }


def _state_path() -> Path:
    return get_config_dir() / "mamed_state.json"


def get_mode_state() -> Dict[str, Any]:
    """Kalıcı Mamed mod durumunu döndürür (PC, mobil ve Telegram arasında ortak)."""
    modes = _mode_definitions()
    default_state: Dict[str, Any] = {"mode": "standard", "auto_route": False}
    with _STATE_LOCK:
        path = _state_path()
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    mode_val = loaded.get("mode", "standard")
                    if mode_val in modes:
                        default_state["mode"] = mode_val
                    default_state["auto_route"] = bool(loaded.get("auto_route", False))
            except Exception:
                pass
    mode_id: ModeId = default_state["mode"]
    return {
        "mode": mode_id,
        "auto_route": default_state["auto_route"],
        "effective_model": modes[mode_id]["model"],
        "modes": modes,
        "assistant_name": "Mamed",
        "wake_phrases": ["Mamed", "Mamed uyan"],
    }


def set_mode_state(
    *,
    mode: Optional[str] = None,
    auto_route: Optional[bool] = None,
) -> Dict[str, Any]:
    """Kalıcı Mamed mod durumunu günceller."""
    modes = _mode_definitions()
    with _STATE_LOCK:
        current = get_mode_state()
        new_mode = current["mode"]
        new_auto = current["auto_route"]
        if mode is not None:
            if mode not in modes:
                raise ValueError(f"Geçersiz mod: {mode}")
            new_mode = mode
        if auto_route is not None:
            new_auto = bool(auto_route)

        path = _state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"mode": new_mode, "auto_route": new_auto}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return get_mode_state()


def _clean_voice_command(text: str) -> str:
    """Uyandırma önek/soneklerini ve noktalama işaretlerini temizler."""
    stripped = strip_wake_prefix(text)
    stripped = _TRAILING_WAKE_RE.sub("", stripped).strip(" ,.:;!?-\t\r\n")
    norm = _normalize_tr(stripped)
    norm = re.sub(r"[^\w\s]", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    return re.sub(r"^uyan\b\s*", "", norm).strip()


def detect_mode_voice_command(text: str) -> Optional[Dict[str, Any]]:
    """Türkçe sesli/yazılı mod değiştirme komutlarını tanır."""
    cleaned = _clean_voice_command(text)
    if not cleaned or len(cleaned) > 80:
        return None
    if _NON_COMMAND_GUARD_RE.search(cleaned):
        return None
    if _STATUS_QUESTION_RE.search(cleaned) and not _POLITE_QUESTION_RE.search(cleaned):
        return None

    compact_tokens = [tok for tok in cleaned.split() if tok not in _FILLER_TOKENS]
    compact = " ".join(compact_tokens)
    if not compact:
        return None

    # Otomatik yönlendirme komutları (önce kontrol edilir)
    if _AUTO_ROUTE_DISABLE_RE.search(cleaned) or compact in {
        "otomatik kapali",
        "oto kapali",
        "manuel mod",
    }:
        return {"auto_route": False, "reply": "Otomatik karmaşıklık yönlendirmesi kapatıldı."}

    if _AUTO_ROUTE_ENABLE_RE.search(cleaned) or compact in {
        "otomatik mod",
        "oto mod",
        "otomatik yonlendirme",
        "oto yonlendirme",
    }:
        return {"auto_route": True, "reply": "Otomatik karmaşıklık yönlendirmesi açıldı."}

    # Açık mod değiştirme komutları (Hızlı / Dengeli / Derin)
    for mode_id, mode_intent_re, bare_phrases, reply in _COMPILED_MODE_PATTERNS:
        if mode_intent_re.search(cleaned) or compact in bare_phrases:
            return {"mode": mode_id, "reply": reply}

    return None


detect_voice_mode_command = detect_mode_voice_command


_DEEP_KEYWORDS = (
    "mimari", "kod yaz", "hata ayikla", "debug", "refactor", "analiz et",
    "arastir", "karsilastir", "planla", "algoritma", "guvenlik", "optimize",
    "detayli", "kapsamli", "tasarla", "neden calismiyor", "dokuman",
)


def auto_route_mode(text: str) -> ModeId:
    """Mesaj karmaşıklığına göre otomatik mod seçer."""
    if is_wake_only_phrase(text):
        return "fast"
    stripped = strip_wake_prefix(text)
    norm = _normalize_tr(stripped or text)
    if not norm:
        return "standard"
    if len(norm) > 220 or "```" in text or any(k in norm for k in _DEEP_KEYWORDS):
        return "deep"
    if (len(norm) <= 45 and "?" not in norm) or norm.startswith(
        ("selam", "merhaba", "gunaydin", "saat kac", "nasilsin", "buradayim")
    ):
        return "fast"
    return "standard"


def build_campus_live_context() -> str:
    """Ders programı, yaklaşan sınavlar/quizler, yemekhane ve son hoca mailleri için güncel özet üretir."""
    sections: list[str] = []
    try:
        try:
            now_tr = datetime.now(ZoneInfo("Europe/Istanbul"))
        except Exception:
            now_tr = datetime.now(timezone(timedelta(hours=3)))
        today_tr = now_tr.date()

        from openjarvis.intelligence.campus_store import (
            WEEKDAYS_CANONICAL,
            WEEKDAY_LABELS_TR,
            load_dining_config,
            load_schedule,
            query_exams,
        )

        sched = load_schedule()
        sched_lines: list[str] = []
        for day_key in WEEKDAYS_CANONICAL:
            entries = sched.days.get(day_key) or []
            if not entries:
                continue
            label = WEEKDAY_LABELS_TR.get(day_key, day_key)
            courses = "; ".join(
                f"{e.start_time}-{e.end_time} {e.course_code} {e.course_name}"
                + (f" ({e.room})" if e.room else "")
                for e in entries
            )
            sched_lines.append(f"- {label}: {courses}")
        if sched_lines:
            sections.append("Haftalık Ders Programı:\n" + "\n".join(sched_lines))

        exams = query_exams(include_past=False, reference_date=today_tr)
        if exams:
            exam_lines: list[str] = []
            for ex in exams[:15]:
                src = " [Mailden Quiz]" if ex.get("source") == "mail_quiz" else ""
                note = f" | Not: {ex['notes']}" if ex.get("notes") else ""
                tm = ex.get("time") or "saat belirtilmemiş"
                rm = f" | Derslik: {ex['room']}" if ex.get("room") else ""
                exam_lines.append(
                    f"- {ex.get('date')} ({tm}) | {ex.get('course_code')} {ex.get('course_name')} "
                    f"[{ex.get('exam_type_label', 'Sınav')}{src}] ({ex.get('days_remaining_text', '')}){rm}{note}"
                )
            sections.append("Yaklaşan Sınavlar ve Quizler:\n" + "\n".join(exam_lines))

        today_iso = today_tr.isoformat()
        dcfg = load_dining_config()
        if dcfg.cached_date == today_iso and dcfg.cached_menu_text:
            sections.append("Bugünün Yemekhane Menüsü:\n" + dcfg.cached_menu_text)
        else:
            now_mono = time.monotonic()
            last_miss = _DINING_MISS_COOLDOWN.get(today_iso)
            if last_miss is None or (now_mono - last_miss) >= _DINING_MISS_COOLDOWN_SECONDS:
                from openjarvis.server.campus_dining import fetch_daily_dining_menu

                dining_res = fetch_daily_dining_menu(target_date=today_tr)
                if dining_res.get("available") and dining_res.get("menu_text"):
                    _DINING_MISS_COOLDOWN.pop(today_iso, None)
                    sections.append("Bugünün Yemekhane Menüsü:\n" + str(dining_res["menu_text"]))
                else:
                    _DINING_MISS_COOLDOWN[today_iso] = now_mono
                    reason = str(
                        dining_res.get("reason")
                        or "Bugün için yayınlanmış yemek menüsü bulunmuyor."
                    )
                    sections.append(f"Bugünün Yemekhane Durumu ({today_iso}): {reason}")
            else:
                sections.append(
                    f"Bugünün Yemekhane Durumu ({today_iso}): Bugün için yayınlanmış yemek menüsü bulunmuyor."
                )
    except Exception:
        pass

    try:
        from openjarvis.intelligence.school_mail_analyzer import load_recent_school_mails

        mails = load_recent_school_mails(limit=3, only_professor=True)
        if mails:
            mail_lines = [
                f"- {m.get('professor_name', 'Hoca')}: {m.get('summary') or m.get('subject', '')}"
                for m in mails
            ]
            sections.append("Son Hoca E-Postaları:\n" + "\n".join(mail_lines))
    except Exception:
        pass

    if not sections:
        return ""
    return (
        "\n\n[GÜNCEL KAMPÜS VE SINAV BİLGİLERİ — Bu veriler kullanıcının güncel kayıtlarıdır; "
        "ders, sınav, quiz, yemek veya hoca maili sorulursa doğrudan bunlara dayanarak kesin ve net yanıt ver:]\n"
        + "\n\n".join(sections)
    )


def resolve_effective_mode(
    requested_mode: Optional[str],
    user_text: str,
) -> tuple[ModeId, Dict[str, Any], Optional[str]]:
    """İstek için geçerli modu, yapılandırmayı ve varsa doğrudan mod değiştirme yanıtını döndürür."""
    modes = _mode_definitions()
    cmd = detect_mode_voice_command(user_text)
    if cmd is not None:
        updated = set_mode_state(
            mode=cmd.get("mode"),
            auto_route=cmd.get("auto_route"),
        )
        m_id: ModeId = updated["mode"]
        return m_id, modes[m_id], cmd["reply"]

    state = get_mode_state()
    if requested_mode in modes:
        chosen: ModeId = requested_mode  # type: ignore[assignment]
    elif state["auto_route"] and user_text:
        chosen = auto_route_mode(user_text)
    else:
        chosen = state["mode"]
    selected_cfg = dict(modes[chosen])
    if is_wake_only_phrase(user_text):
        wake_note = (
            "UYANDIRMA KARŞILAMASI: Kullanıcı yalnızca seni uyandırdı. "
            "Kısa, doğal, sesli okumaya uygun tek veya en fazla iki cümlelik Türkçe karşılama ver."
        )
        base_addendum = selected_cfg.get("system_addendum") or ""
        selected_cfg["system_addendum"] = f"{base_addendum}\n\n{wake_note}".strip()
        return chosen, selected_cfg, None

    campus_ctx = build_campus_live_context()
    if campus_ctx:
        selected_cfg["system_addendum"] = (selected_cfg.get("system_addendum") or "") + campus_ctx
    return chosen, selected_cfg, None


# ---- FastAPI Router ----

mamed_router = APIRouter(prefix="/v1/mamed", tags=["mamed"])


class ModeUpdateRequest(BaseModel):
    mode: Optional[ModeId] = None
    auto_route: Optional[bool] = None


@mamed_router.get("/mode")
async def get_mamed_mode():
    """Aktif Mamed görev modunu ve mevcut mod tanımlarını döndürür."""
    return get_mode_state()


@mamed_router.put("/mode")
async def update_mamed_mode(body: ModeUpdateRequest):
    """Mamed görev modunu veya otomatik yönlendirmeyi günceller."""
    try:
        return set_mode_state(mode=body.mode, auto_route=body.auto_route)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


__all__ = [
    "ModeId",
    "auto_route_mode",
    "detect_mode_voice_command",
    "detect_voice_mode_command",
    "get_mode_state",
    "is_wake_only_phrase",
    "mamed_router",
    "resolve_effective_mode",
    "set_mode_state",
    "strip_wake_prefix",
]
