"""Kampüs Asistanı Mamed araçları (ders programı, sınav takvimi/quiz ve yemekhane)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Optional, Union

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.intelligence.campus_store import (
    WEEKDAYS_CANONICAL,
    WEEKDAY_LABELS_TR,
    format_daily_schedule_message,
    get_campus_dir,
    load_dining_config,
    load_schedule,
    query_exams,
)
from openjarvis.security.capabilities import Capability
from openjarvis.tools._stubs import BaseTool, ToolSpec


@ToolRegistry.register("campus_schedule")
class CampusScheduleTool(BaseTool):
    """Haftalık veya günlük ders programını yerel campus/schedule.json dosyasından okur."""

    tool_id = "campus_schedule"
    is_local = True

    def __init__(self, campus_dir: Optional[Union[Path, str]] = None) -> None:
        self._campus_dir = Path(campus_dir).expanduser() if campus_dir is not None else None

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="campus_schedule",
            description=(
                "Kullanıcının ders programını okur. 'Bugün hangi derslerim var?', "
                "'Yarın dersim var mı?', 'Çarşamba programı ne?' veya 'Haftalık ders programım' "
                "sorularında kullanılır."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "day": {
                        "type": "string",
                        "description": (
                            "Gün veya tarih: 'bugün' (varsayılan), 'yarın', 'pazartesi..pazar', "
                            "'YYYY-MM-DD' veya tüm hafta için 'hafta'."
                        ),
                    },
                },
            },
            category="campus",
            required_capabilities=[Capability.FILE_READ.value],
        )

    def execute(self, **params: Any) -> ToolResult:
        raw_day = str(params.get("day") or "bugün").strip()
        target_dir = get_campus_dir(self._campus_dir)

        if raw_day.lower() in ("hafta", "haftalik", "haftalık", "tumu", "tümü", "hepsi", "all"):
            schedule = load_schedule(target_dir)
            sections: list[str] = []
            total = 0
            for day_key in WEEKDAYS_CANONICAL:
                entries = schedule.days.get(day_key, [])
                if not entries:
                    continue
                total += len(entries)
                lines = [f"{WEEKDAY_LABELS_TR[day_key]}:"]
                for entry in entries:
                    time_part = (
                        f"{entry.start_time}-{entry.end_time}"
                        if entry.start_time and entry.end_time
                        else (entry.start_time or "Saat yok")
                    )
                    title = " ".join(p for p in (entry.course_code, entry.course_name) if p)
                    room_part = f" ({entry.room})" if entry.room else ""
                    lines.append(f"  - {time_part} | {title}{room_part}")
                sections.append("\n".join(lines))

            if not sections:
                return ToolResult(
                    tool_name=self.spec.name,
                    success=True,
                    content="Kayıtlı haftalık ders programı henüz bulunmuyor.",
                    metadata={"count": 0, "campus_dir": str(target_dir)},
                )
            return ToolResult(
                tool_name=self.spec.name,
                success=True,
                content="\n\n".join(sections),
                metadata={"count": total, "schedule": schedule.to_dict()},
            )

        try:
            message = format_daily_schedule_message(
                raw_day,
                campus_dir=target_dir,
                none_if_empty=False,
            )
        except ValueError as exc:
            return ToolResult(
                tool_name=self.spec.name,
                success=False,
                content=str(exc),
                metadata={"campus_dir": str(target_dir)},
            )

        return ToolResult(
            tool_name=self.spec.name,
            success=True,
            content=message or "",
            metadata={"day": raw_day, "campus_dir": str(target_dir)},
        )


@ToolRegistry.register("campus_exams")
class CampusExamsTool(BaseTool):
    """Sınav takvimini ve mailden yakalanan quizleri yerel campus/exams.json dosyasından okur."""

    tool_id = "campus_exams"
    is_local = True

    def __init__(self, campus_dir: Optional[Union[Path, str]] = None) -> None:
        self._campus_dir = Path(campus_dir).expanduser() if campus_dir is not None else None

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="campus_exams",
            description=(
                "Yaklaşan sınavları, vizeleri, finalleri ve mailden yakalanan quiz/ek sınavları "
                "sorgular. 'Sınavlarım ne zaman?', 'ME303 sınavı hangi gün?', 'Yaklaşan quiz var mı?' "
                "gibi sorularda kullanılır."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "course_query": {
                        "type": "string",
                        "description": "İsteğe bağlı ders kodu, ders adı veya konu filtresi (örn. 'ME303').",
                    },
                    "exam_type": {
                        "type": "string",
                        "description": "İsteğe bağlı sınav türü filtresi: vize, final, quiz, lab, butunleme, diger.",
                    },
                    "include_past": {
                        "type": "boolean",
                        "description": "True ise geçmiş sınavları da dahil eder (varsayılan False).",
                    },
                },
            },
            category="campus",
            required_capabilities=[Capability.FILE_READ.value],
        )

    def execute(self, **params: Any) -> ToolResult:
        course_query = str(params.get("course_query") or "").strip()
        exam_type = str(params.get("exam_type") or "").strip()
        include_past = bool(params.get("include_past", False))
        target_dir = get_campus_dir(self._campus_dir)

        items = query_exams(
            course_query=course_query,
            include_past=include_past,
            exam_type=exam_type,
            campus_dir=target_dir,
        )
        if not items:
            if course_query or exam_type:
                msg = "Belirtilen filtreyle eşleşen yaklaşan sınav veya quiz bulunamadı."
            else:
                msg = "Kayıtlı yaklaşan sınav veya quiz bulunamadı."
            return ToolResult(
                tool_name=self.spec.name,
                success=True,
                content=msg,
                metadata={"count": 0, "items": [], "campus_dir": str(target_dir)},
            )

        lines: list[str] = []
        for idx, item in enumerate(items, start=1):
            title = " ".join(
                p for p in (item.get("course_code", ""), item.get("course_name", "")) if p
            ) or "Ders belirtilmedi"
            label = item.get("exam_type_label", "Sınav")
            date_str = item.get("date") or "Tarih belirsiz"
            time_str = f" {item['time']}" if item.get("time") else ""
            rem = item.get("days_remaining_text", "")
            extras: list[str] = []
            if item.get("room"):
                extras.append(f"Derslik: {item['room']}")
            if item.get("topics"):
                extras.append(f"Konu: {item['topics']}")
            if item.get("source") == "mail_quiz":
                extras.append("Kaynak: Hoca maili")
            extra_str = f" | {', '.join(extras)}" if extras else ""
            lines.append(
                f"{idx}. [{label}] {title} — {date_str}{time_str} ({rem}){extra_str}"
            )

        return ToolResult(
            tool_name=self.spec.name,
            success=True,
            content="\n".join(lines),
            metadata={"count": len(items), "items": items, "campus_dir": str(target_dir)},
        )


@ToolRegistry.register("campus_dining")
class CampusDiningTool(BaseTool):
    """Günlük yemekhane menüsü önbelleğini yerel campus/dining_config.json dosyasından okur."""

    tool_id = "campus_dining"
    is_local = True

    def __init__(self, campus_dir: Optional[Union[Path, str]] = None) -> None:
        self._campus_dir = Path(campus_dir).expanduser() if campus_dir is not None else None

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="campus_dining",
            description=(
                "Okul yemekhanesinin günlük menüsünü okur. 'Bugün okulda yemek ne?' veya "
                "'Yemekhane menüsü ne?' sorularında kullanılır."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "date": {
                        "type": "string",
                        "description": "İsteğe bağlı tarih (YYYY-MM-DD); varsayılan bugün.",
                    },
                },
            },
            category="campus",
            required_capabilities=[Capability.FILE_READ.value],
        )

    def execute(self, **params: Any) -> ToolResult:
        requested_date = str(params.get("date") or date.today().isoformat()).strip()
        target_dir = get_campus_dir(self._campus_dir)
        cfg = load_dining_config(target_dir)

        if not cfg.cached_menu_text:
            url_note = f" (Yemekhane adresi: {cfg.url})" if cfg.url else ""
            return ToolResult(
                tool_name=self.spec.name,
                success=True,
                content=f"Henüz kayıtlı günlük yemekhane menüsü bulunmuyor{url_note}.",
                metadata={"has_menu": False, "config": cfg.to_dict()},
            )

        if cfg.cached_date and cfg.cached_date != requested_date:
            content = (
                f"İstenen tarih ({requested_date}) için güncel menü henüz önbellekte yok; "
                f"kayıtlı son menü ({cfg.cached_date}):\n{cfg.cached_menu_text}"
            )
            is_fresh = False
        else:
            header_date = cfg.cached_date or requested_date
            content = f"{header_date} Yemekhane Menüsü:\n{cfg.cached_menu_text}"
            is_fresh = True

        return ToolResult(
            tool_name=self.spec.name,
            success=True,
            content=content,
            metadata={"has_menu": True, "is_fresh": is_fresh, "config": cfg.to_dict()},
        )


__all__ = ["CampusDiningTool", "CampusExamsTool", "CampusScheduleTool"]
