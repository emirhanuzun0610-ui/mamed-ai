"""Mamed 7/24 Kampus Zamanlayicisi (07:00 Ders Programi ve 11:00 Okul Yemegi)."""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

load_dotenv(_REPO_ROOT / "api_keys.env")

from openjarvis.core.paths import get_config_dir  # noqa: E402
from openjarvis.intelligence.campus_store import (  # noqa: E402
    format_daily_schedule_message,
    get_campus_dir,
    load_dining_config,
)
from openjarvis.server.campus_dining import fetch_daily_dining_menu  # noqa: E402
from openjarvis.server.school_mail_watcher import (  # noqa: E402
    SchoolMailConfig,
    acquire_single_instance_mutex,
    release_single_instance_mutex,
    send_telegram_notification,
)

SCHEDULER_MUTEX_NAME = "Local\\MamedCampusScheduler_SingleInstance"


def _istanbul_now() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Istanbul"))
    except Exception:
        return datetime.now(timezone(timedelta(hours=3)))


def _setup_logger() -> logging.Logger:
    logger = logging.getLogger("mamed.campus_scheduler")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    log_dir = get_config_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(
        log_dir / "campus_scheduler.log",
        maxBytes=1_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(sh)
    return logger


def _state_path(campus_dir: Optional[Path] = None) -> Path:
    return get_campus_dir(campus_dir) / "scheduler_state.json"


def load_scheduler_state(campus_dir: Optional[Path] = None) -> Dict[str, Any]:
    path = _state_path(campus_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_scheduler_state(state: Dict[str, Any], campus_dir: Optional[Path] = None) -> None:
    path = _state_path(campus_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _schedule_notify_hm(campus_dir: Optional[Path] = None) -> tuple[int, int]:
    sched_path = get_campus_dir(campus_dir) / "schedule.json"
    if sched_path.is_file():
        try:
            raw = json.loads(sched_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                h = max(0, min(23, int(raw.get("notify_hour", 7))))
                m = max(0, min(59, int(raw.get("notify_minute", 0))))
                return h, m
        except Exception:
            pass
    return 7, 0


def _within_window(now: datetime, hour: int, minute: int, window_minutes: int = 30) -> bool:
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    delta_min = (now - target).total_seconds() / 60.0
    return 0.0 <= delta_min < float(window_minutes)


def send_schedule_notification(
    target_date: Optional[date] = None,
    *,
    dry_run: bool = False,
    campus_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    d = target_date or _istanbul_now().date()
    msg = format_daily_schedule_message(d, campus_dir=campus_dir, none_if_empty=True)
    if not msg:
        return {"sent": False, "reason": "empty_day", "message": "", "date": d.isoformat()}
    if dry_run:
        return {"sent": True, "dry_run": True, "message": msg, "date": d.isoformat()}
    cfg = SchoolMailConfig.from_env()
    if not cfg.telegram_configured:
        return {"sent": False, "reason": "telegram_unconfigured", "message": msg, "date": d.isoformat()}
    ok, err = send_telegram_notification(cfg.telegram_bot_token, cfg.telegram_chat_ids, msg)
    return {"sent": ok, "error": err, "message": msg, "date": d.isoformat()}


def send_dining_notification(
    target_date: Optional[date] = None,
    *,
    dry_run: bool = False,
    campus_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    d = target_date or _istanbul_now().date()
    res = fetch_daily_dining_menu(target_date=d, force_refresh=True, campus_dir=campus_dir)
    if not res.get("available") or not res.get("menu_text"):
        return {
            "sent": False,
            "reason": res.get("reason") or "unavailable",
            "message": "",
            "date": d.isoformat(),
        }
    msg = str(res["menu_text"])
    if dry_run:
        return {"sent": True, "dry_run": True, "message": msg, "date": d.isoformat()}
    cfg = SchoolMailConfig.from_env()
    if not cfg.telegram_configured:
        return {"sent": False, "reason": "telegram_unconfigured", "message": msg, "date": d.isoformat()}
    ok, err = send_telegram_notification(cfg.telegram_bot_token, cfg.telegram_chat_ids, msg)
    return {"sent": ok, "error": err, "message": msg, "date": d.isoformat()}


def run_scheduler_tick(
    now: Optional[datetime] = None,
    *,
    dry_run: bool = False,
    campus_dir: Optional[Path] = None,
    logger: Optional[logging.Logger] = None,
) -> Dict[str, Any]:
    log = logger or _setup_logger()
    cur = now or _istanbul_now()
    today_iso = cur.date().isoformat()
    state = load_scheduler_state(campus_dir)
    actions: Dict[str, Any] = {"date": today_iso}

    sh, sm = _schedule_notify_hm(campus_dir)
    if state.get("last_schedule_sent_date") != today_iso and _within_window(cur, sh, sm):
        res = send_schedule_notification(cur.date(), dry_run=dry_run, campus_dir=campus_dir)
        actions["schedule"] = res
        if res.get("sent") or res.get("reason") == "empty_day":
            state["last_schedule_sent_date"] = today_iso
            if not dry_run:
                save_scheduler_state(state, campus_dir)
            log.info("Gunluk ders programi kontrolu: sent=%s reason=%s", res.get("sent"), res.get("reason", "-"))

    dcfg = load_dining_config(campus_dir)
    if state.get("last_dining_sent_date") != today_iso and _within_window(
        cur, dcfg.notify_hour, dcfg.notify_minute
    ):
        res = send_dining_notification(cur.date(), dry_run=dry_run, campus_dir=campus_dir)
        actions["dining"] = res
        if res.get("sent") or not res.get("error"):
            state["last_dining_sent_date"] = today_iso
            if not dry_run:
                save_scheduler_state(state, campus_dir)
            log.info("Gunluk yemekhane kontrolu: sent=%s reason=%s", res.get("sent"), res.get("reason", "-"))

    return actions


def main() -> int:
    parser = argparse.ArgumentParser(description="Mamed 7/24 Kampus Zamanlayicisi")
    parser.add_argument("--send-schedule-now", action="store_true", help="Ders programini hemen gonder")
    parser.add_argument("--send-dining-now", action="store_true", help="Yemekhane menusunu hemen gonder")
    parser.add_argument("--date", default="", help="Hedef tarih (YYYY-MM-DD)")
    parser.add_argument("--dry-run", action="store_true", help="Telegram'a gondermeden ciktiyi yazdir")
    parser.add_argument("--once", action="store_true", help="Tek dongu calistir ve cik")
    args = parser.parse_args()

    target_date: Optional[date] = None
    if args.date:
        target_date = date.fromisoformat(args.date)

    if args.send_schedule_now:
        res = send_schedule_notification(target_date, dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if (res.get("sent") or res.get("reason") == "empty_day") else 1

    if args.send_dining_now:
        res = send_dining_notification(target_date, dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if (res.get("sent") or not res.get("error")) else 1

    if args.once:
        res = run_scheduler_tick(dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    log = _setup_logger()
    mutex = acquire_single_instance_mutex(SCHEDULER_MUTEX_NAME)
    if mutex is None:
        log.info("Kampus zamanlayicisi zaten calisiyor; ikinci ornek sonlandirildi.")
        return 0

    log.info("Mamed 7/24 Kampus Zamanlayicisi baslatildi (Europe/Istanbul).")
    try:
        while True:
            try:
                run_scheduler_tick(dry_run=args.dry_run, logger=log)
            except Exception as exc:
                log.warning("Zamanlayici dongu hatasi: %s", exc)
            time.sleep(20)
    finally:
        release_single_instance_mutex(mutex)
    return 0


if __name__ == "__main__":
    sys.exit(main())
