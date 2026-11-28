"""Mamed Kampus Asistani REST API uclari (ders programi, sinav/quiz, yemekhane)."""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from openjarvis.intelligence.campus_store import (
    DiningConfig,
    format_daily_schedule_message,
    load_dining_config,
    load_schedule,
    query_exams,
    save_dining_config,
    save_exams,
    save_schedule,
)
from openjarvis.server.campus_dining import fetch_daily_dining_menu
from openjarvis.server.school_mail_watcher import (
    SchoolMailConfig,
    send_telegram_notification,
)

campus_router = APIRouter(
    prefix="/v1/mamed/campus",
    tags=["mamed-campus"],
)


class ScheduleUpdateRequest(BaseModel):
    days: Dict[str, List[Dict[str, Any]]]


class ExamsUpdateRequest(BaseModel):
    exams: List[Dict[str, Any]]


class DiningUpdateRequest(BaseModel):
    url: Optional[str] = None
    notify_hour: Optional[int] = None
    notify_minute: Optional[int] = None


class CampusTestNotifyRequest(BaseModel):
    kind: Literal["schedule", "dining"]
    target_date: Optional[str] = None


@campus_router.get("/schedule")
async def get_campus_schedule():
    """Haftalik ders programini ve bugunun Telegram mesaj onizlemesini dondurur."""
    sched = load_schedule()
    return {
        **sched.to_dict(),
        "today_message": format_daily_schedule_message(),
    }


@campus_router.put("/schedule")
async def update_campus_schedule(body: ScheduleUpdateRequest):
    """Haftalik ders programini gunceller."""
    save_schedule({"days": body.days})
    sched = load_schedule()
    return {
        "status": "updated",
        **sched.to_dict(),
        "today_message": format_daily_schedule_message(),
    }


@campus_router.get("/exams")
async def get_campus_exams(include_past: bool = True, course_query: str = ""):
    """Sinav ve mailden yakalanan quiz listesini dondurur."""
    return {
        "exams": query_exams(course_query=course_query, include_past=include_past),
    }


@campus_router.put("/exams")
async def update_campus_exams(body: ExamsUpdateRequest):
    """Sinav listesini kaydeder."""
    save_exams(body.exams)
    return {
        "status": "updated",
        "exams": query_exams(include_past=True),
    }


@campus_router.get("/dining")
async def get_campus_dining(refresh: bool = False):
    """Yemekhane yapilandirmasini ve gunun menusunu dondurur."""
    cfg = load_dining_config()
    menu = await asyncio.to_thread(fetch_daily_dining_menu, force_refresh=refresh)
    return {
        "config": cfg.to_dict(),
        "menu": menu,
    }


@campus_router.put("/dining")
async def update_campus_dining(body: DiningUpdateRequest):
    """Yemekhane URL ve bildirim saatini gunceller."""
    cur = load_dining_config()
    updated = DiningConfig.from_dict(
        {
            "url": body.url if body.url is not None else cur.url,
            "notify_hour": body.notify_hour if body.notify_hour is not None else cur.notify_hour,
            "notify_minute": body.notify_minute if body.notify_minute is not None else cur.notify_minute,
            "cached_date": "" if body.url is not None and body.url.strip() != cur.url else cur.cached_date,
            "cached_menu_text": "" if body.url is not None and body.url.strip() != cur.url else cur.cached_menu_text,
        }
    )
    save_dining_config(updated)
    menu = await asyncio.to_thread(fetch_daily_dining_menu, force_refresh=True)
    return {
        "status": "updated",
        "config": load_dining_config().to_dict(),
        "menu": menu,
    }


@campus_router.post("/test-notify")
async def test_campus_notify(body: CampusTestNotifyRequest):
    """Ders programi veya yemekhane bildirimini Telegram'a deneme olarak gonderir."""
    parsed_date: Optional[date] = None
    if body.target_date:
        try:
            parsed_date = date.fromisoformat(body.target_date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Gecersiz tarih formati (YYYY-MM-DD).") from exc

    if body.kind == "schedule":
        msg = format_daily_schedule_message(parsed_date) or "Bugun icin kayitli ders bulunmuyor."
    else:
        menu = await asyncio.to_thread(
            fetch_daily_dining_menu,
            target_date=parsed_date,
            force_refresh=True,
        )
        msg = menu.get("menu_text") or menu.get("reason") or "Bugun icin yemek menusu bulunamadi."

    cfg = SchoolMailConfig.from_env()
    if not cfg.telegram_configured:
        return {
            "sent": False,
            "message": msg,
            "error": "TELEGRAM_BOT_TOKEN veya TELEGRAM_ALLOWED_CHAT_IDS eksik.",
        }

    ok, err = await asyncio.to_thread(
        send_telegram_notification,
        cfg.telegram_bot_token,
        cfg.telegram_chat_ids,
        msg,
    )
    return {"sent": ok, "message": msg, "error": err}


__all__ = ["campus_router"]
