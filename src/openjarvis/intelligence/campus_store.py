"""Kampüs Asistanı depolama, sorgulama ve belge ayrıştırma modülü.

``~/.openjarvis/campus/`` (``OPENJARVIS_HOME/campus/``) altında üç JSON dosyasını
yönetir:
- ``schedule.json``: Haftalık ders programı
- ``exams.json``: Sınavlar ve mailden yakalanan quizler
- ``dining_config.json``: Yemekhane URL'i, bildirim saati ve günlük menü önbelleği
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import unicodedata
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Literal,
    Mapping,
    Optional,
    Sequence,
    Tuple,
    Union,
)

from openjarvis.core.paths import get_config_dir

logger = logging.getLogger(__name__)

_CAMPUS_LOCK = threading.RLock()

WEEKDAYS_CANONICAL: Tuple[str, ...] = (
    "pazartesi",
    "sali",
    "carsamba",
    "persembe",
    "cuma",
    "cumartesi",
    "pazar",
)

WEEKDAY_LABELS_TR: Dict[str, str] = {
    "pazartesi": "Pazartesi",
    "sali": "Salı",
    "carsamba": "Çarşamba",
    "persembe": "Perşembe",
    "cuma": "Cuma",
    "cumartesi": "Cumartesi",
    "pazar": "Pazar",
}

_MONTHS_TR: Dict[int, str] = {
    1: "Ocak",
    2: "Şubat",
    3: "Mart",
    4: "Nisan",
    5: "Mayıs",
    6: "Haziran",
    7: "Temmuz",
    8: "Ağustos",
    9: "Eylül",
    10: "Ekim",
    11: "Kasım",
    12: "Aralık",
}

_MONTH_NAME_TO_NUM: Dict[str, int] = {
    "ocak": 1,
    "subat": 2,
    "mart": 3,
    "nisan": 4,
    "mayis": 5,
    "haziran": 6,
    "temmuz": 7,
    "agustos": 8,
    "eylul": 9,
    "ekim": 10,
    "kasim": 11,
    "aralik": 12,
}

_DAY_ALIASES: Dict[str, str] = {
    "pazartesi": "pazartesi",
    "pzt": "pazartesi",
    "monday": "pazartesi",
    "mon": "pazartesi",
    "sali": "sali",
    "sal": "sali",
    "tuesday": "sali",
    "tue": "sali",
    "carsamba": "carsamba",
    "car": "carsamba",
    "crs": "carsamba",
    "wednesday": "carsamba",
    "wed": "carsamba",
    "persembe": "persembe",
    "per": "persembe",
    "prs": "persembe",
    "thursday": "persembe",
    "thu": "persembe",
    "cuma": "cuma",
    "cum": "cuma",
    "friday": "cuma",
    "fri": "cuma",
    "cumartesi": "cumartesi",
    "cmt": "cumartesi",
    "ctesi": "cumartesi",
    "saturday": "cumartesi",
    "sat": "cumartesi",
    "pazar": "pazar",
    "paz": "pazar",
    "pzr": "pazar",
    "sunday": "pazar",
    "sun": "pazar",
}

ExamType = Literal["vize", "final", "quiz", "lab", "butunleme", "diger"]
ExamSource = Literal["manual", "mail_quiz"]

_EXAM_TYPE_LABELS_TR: Dict[str, str] = {
    "vize": "Vize",
    "final": "Final",
    "quiz": "Quiz",
    "lab": "Lab Sınavı",
    "butunleme": "Bütünleme",
    "diger": "Sınav",
}

_TR_LOWER_MAP = str.maketrans({"I": "ı", "İ": "i"})
_TR_ASCII_MAP = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
_COURSE_CODE_RE = re.compile(r"\b([A-Za-z]{2,6}\s?-?\s?\d{3,4}[A-Za-z]?)\b")
_TIME_RANGE_RE = re.compile(
    r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\s*[-–]\s*([01]?\d|2[0-3])[:.]([0-5]\d)\b"
)
_SINGLE_TIME_RE = re.compile(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b")
_ISO_DATE_RE = re.compile(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b")
_TR_NUM_DATE_RE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})(?:[./-](20\d{2}))?\b")
_TR_WORD_DATE_RE = re.compile(
    r"\b(\d{1,2})\s+(ocak|şubat|subat|mart|nisan|mayıs|mayis|haziran|temmuz|"
    r"ağustos|agustos|eylül|eylul|ekim|kasım|kasim|aralık|aralik)(?:\s+(20\d{2}))?\b",
    re.IGNORECASE,
)

DEFAULT_PARSE_MODEL = "gemini-3.5-flash"


def _tr_normalize(text: str) -> str:
    lowered = (text or "").translate(_TR_LOWER_MAP).lower().translate(_TR_ASCII_MAP)
    cleaned = "".join(
        ch for ch in unicodedata.normalize("NFKD", lowered) if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", cleaned).strip()


def _clean_course_code(code: str) -> str:
    raw = re.sub(r"\s+", "", (code or "").strip().upper())
    raw = raw.replace("-", "")
    return raw


def _normalize_hhmm(value: str) -> str:
    text = (value or "").strip().replace(".", ":")
    m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", text)
    if not m:
        return (value or "").strip()
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _normalize_exam_type(value: str) -> ExamType:
    norm = _tr_normalize(value or "")
    if any(tok in norm for tok in ("quiz", "kuiz", "kisa sinav", "pop quiz", "habersiz")):
        return "quiz"
    if any(tok in norm for tok in ("lab", "laboratuvar", "uygulama")):
        return "lab"
    if any(tok in norm for tok in ("vize", "ara sinav", "midterm")):
        return "vize"
    if any(tok in norm for tok in ("butunleme", "but")):
        return "butunleme"
    if "final" in norm:
        return "final"
    return "diger"


def _parse_date_value(value: Any, *, reference_year: Optional[int] = None) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None

    iso_m = _ISO_DATE_RE.search(text)
    if iso_m:
        try:
            return date(int(iso_m.group(1)), int(iso_m.group(2)), int(iso_m.group(3)))
        except ValueError:
            return None

    year_default = reference_year or date.today().year
    word_m = _TR_WORD_DATE_RE.search(_tr_normalize(text))
    if word_m:
        day_num = int(word_m.group(1))
        month_num = _MONTH_NAME_TO_NUM.get(_tr_normalize(word_m.group(2)), 0)
        yr = int(word_m.group(3)) if word_m.group(3) else year_default
        if month_num:
            try:
                return date(yr, month_num, day_num)
            except ValueError:
                return None

    num_m = _TR_NUM_DATE_RE.search(text)
    if num_m:
        day_num = int(num_m.group(1))
        month_num = int(num_m.group(2))
        yr = int(num_m.group(3)) if num_m.group(3) else year_default
        try:
            return date(yr, month_num, day_num)
        except ValueError:
            return None
    return None


def _format_date_tr(d: date) -> str:
    month_label = _MONTHS_TR.get(d.month, str(d.month))
    day_key = WEEKDAYS_CANONICAL[d.weekday()]
    day_label = WEEKDAY_LABELS_TR[day_key]
    return f"{d.day} {month_label} {d.year} {day_label}"


def get_campus_dir(campus_dir: Optional[Union[Path, str]] = None) -> Path:
    """Kampüs JSON dosyalarının bulunduğu dizini döndürür."""
    if campus_dir is not None:
        return Path(campus_dir).expanduser().resolve()
    return (get_config_dir() / "campus").resolve()


def get_schedule_path(campus_dir: Optional[Union[Path, str]] = None) -> Path:
    return get_campus_dir(campus_dir) / "schedule.json"


def get_exams_path(campus_dir: Optional[Union[Path, str]] = None) -> Path:
    return get_campus_dir(campus_dir) / "exams.json"


def get_dining_config_path(campus_dir: Optional[Union[Path, str]] = None) -> Path:
    return get_campus_dir(campus_dir) / "dining_config.json"


def normalize_day_key(
    value: Optional[Union[str, date, datetime]],
    *,
    reference_date: Optional[date] = None,
) -> str:
    """Tarih, göreceli ifade (``bugün``, ``yarın``) veya gün adını kanonik güne çevirir."""
    ref = reference_date or date.today()
    if value is None:
        return WEEKDAYS_CANONICAL[ref.weekday()]
    if isinstance(value, datetime):
        return WEEKDAYS_CANONICAL[value.date().weekday()]
    if isinstance(value, date):
        return WEEKDAYS_CANONICAL[value.weekday()]

    norm = _tr_normalize(str(value))
    if not norm or norm in ("bugun", "today"):
        return WEEKDAYS_CANONICAL[ref.weekday()]
    if norm in ("yarin", "tomorrow"):
        return WEEKDAYS_CANONICAL[(ref + timedelta(days=1)).weekday()]
    if norm in ("dun", "yesterday"):
        return WEEKDAYS_CANONICAL[(ref - timedelta(days=1)).weekday()]

    if norm in _DAY_ALIASES:
        return _DAY_ALIASES[norm]

    parsed_date = _parse_date_value(str(value), reference_year=ref.year)
    if parsed_date is not None:
        return WEEKDAYS_CANONICAL[parsed_date.weekday()]

    for alias, canonical in _DAY_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", norm):
            return canonical

    raise ValueError(f"Tanımlanamayan gün veya tarih ifadesi: {value!r}")


# ---------------------------------------------------------------------------
# Veri Modelleri
# ---------------------------------------------------------------------------


@dataclass
class ScheduleEntry:
    course_code: str = ""
    course_name: str = ""
    start_time: str = ""
    end_time: str = ""
    room: str = ""
    instructor: str = ""
    notes: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "ScheduleEntry":
        if not isinstance(data, Mapping):
            return cls()
        return cls(
            course_code=_clean_course_code(str(data.get("course_code") or "")),
            course_name=str(data.get("course_name") or "").strip(),
            start_time=_normalize_hhmm(str(data.get("start_time") or "")),
            end_time=_normalize_hhmm(str(data.get("end_time") or "")),
            room=str(data.get("room") or "").strip(),
            instructor=str(data.get("instructor") or "").strip(),
            notes=str(data.get("notes") or "").strip(),
        )

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)


def _empty_days_map() -> Dict[str, List[ScheduleEntry]]:
    return {day: [] for day in WEEKDAYS_CANONICAL}


@dataclass
class WeeklySchedule:
    days: Dict[str, List[ScheduleEntry]] = field(default_factory=_empty_days_map)
    updated_at: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "WeeklySchedule":
        days = _empty_days_map()
        if not isinstance(data, Mapping):
            return cls(days=days)

        raw_days = data.get("days") if isinstance(data.get("days"), Mapping) else data
        if isinstance(raw_days, Mapping):
            for raw_key, raw_entries in raw_days.items():
                if raw_key == "updated_at":
                    continue
                try:
                    day_key = normalize_day_key(str(raw_key))
                except ValueError:
                    continue
                if not isinstance(raw_entries, Sequence) or isinstance(
                    raw_entries, (str, bytes)
                ):
                    continue
                for item in raw_entries:
                    entry = (
                        item
                        if isinstance(item, ScheduleEntry)
                        else ScheduleEntry.from_dict(
                            item if isinstance(item, Mapping) else None
                        )
                    )
                    if entry.course_code or entry.course_name:
                        days[day_key].append(entry)

        for day_key in WEEKDAYS_CANONICAL:
            days[day_key].sort(key=lambda e: (e.start_time or "99:99", e.course_code, e.course_name))

        return cls(
            days=days,
            updated_at=str(data.get("updated_at") or "").strip(),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "days": {
                day: [entry.to_dict() for entry in self.days.get(day, [])]
                for day in WEEKDAYS_CANONICAL
            },
            "updated_at": self.updated_at,
        }


@dataclass
class ExamEntry:
    id: str = ""
    course_code: str = ""
    course_name: str = ""
    exam_type: ExamType = "diger"
    date: str = ""  # YYYY-MM-DD
    time: str = ""  # HH:MM
    room: str = ""
    topics: str = ""
    source: ExamSource = "manual"
    source_mail_uid: str = ""
    notes: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "ExamEntry":
        if not isinstance(data, Mapping):
            return cls(id=uuid.uuid4().hex[:12])
        raw_id = str(data.get("id") or "").strip() or uuid.uuid4().hex[:12]
        raw_source = str(data.get("source") or "manual").strip().lower()
        source: ExamSource = "mail_quiz" if raw_source == "mail_quiz" else "manual"
        parsed_d = _parse_date_value(data.get("date"))
        date_str = parsed_d.isoformat() if parsed_d else str(data.get("date") or "").strip()
        return cls(
            id=raw_id,
            course_code=_clean_course_code(str(data.get("course_code") or "")),
            course_name=str(data.get("course_name") or "").strip(),
            exam_type=_normalize_exam_type(str(data.get("exam_type") or "diger")),
            date=date_str,
            time=_normalize_hhmm(str(data.get("time") or "")),
            room=str(data.get("room") or "").strip(),
            topics=str(data.get("topics") or "").strip(),
            source=source,
            source_mail_uid=str(data.get("source_mail_uid") or "").strip(),
            notes=str(data.get("notes") or "").strip(),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DiningConfig:
    url: str = ""
    notify_hour: int = 11
    notify_minute: int = 0
    cached_date: str = ""
    cached_menu_text: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "DiningConfig":
        if not isinstance(data, Mapping):
            return cls()
        try:
            hour = max(0, min(23, int(data.get("notify_hour", 11))))
        except (TypeError, ValueError):
            hour = 11
        try:
            minute = max(0, min(59, int(data.get("notify_minute", 0))))
        except (TypeError, ValueError):
            minute = 0
        return cls(
            url=str(data.get("url") or "").strip(),
            notify_hour=hour,
            notify_minute=minute,
            cached_date=str(data.get("cached_date") or "").strip(),
            cached_menu_text=str(data.get("cached_menu_text") or "").strip(),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# JSON Okuma / Yazma
# ---------------------------------------------------------------------------


def load_schedule(campus_dir: Optional[Union[Path, str]] = None) -> WeeklySchedule:
    path = get_schedule_path(campus_dir)
    with _CAMPUS_LOCK:
        if not path.is_file():
            return WeeklySchedule()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("schedule.json okunamadı (%s): %s", path, exc)
            return WeeklySchedule()
        return WeeklySchedule.from_dict(raw if isinstance(raw, Mapping) else None)


def save_schedule(
    schedule: Union[WeeklySchedule, Mapping[str, Any]],
    campus_dir: Optional[Union[Path, str]] = None,
) -> Path:
    model = (
        schedule
        if isinstance(schedule, WeeklySchedule)
        else WeeklySchedule.from_dict(schedule)
    )
    model.updated_at = datetime.now().astimezone().isoformat()
    path = get_schedule_path(campus_dir)
    with _CAMPUS_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(model.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return path


def get_day_schedule(
    day: Optional[Union[str, date, datetime]] = None,
    *,
    campus_dir: Optional[Union[Path, str]] = None,
    reference_date: Optional[date] = None,
) -> Tuple[str, List[ScheduleEntry]]:
    day_key = normalize_day_key(day, reference_date=reference_date)
    schedule = load_schedule(campus_dir)
    return day_key, list(schedule.days.get(day_key, []))


def load_exams(campus_dir: Optional[Union[Path, str]] = None) -> List[ExamEntry]:
    path = get_exams_path(campus_dir)
    with _CAMPUS_LOCK:
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("exams.json okunamadı (%s): %s", path, exc)
            return []
        if isinstance(raw, Mapping) and isinstance(raw.get("exams"), Sequence):
            items = raw["exams"]
        elif isinstance(raw, list):
            items = raw
        else:
            return []
        return [
            ExamEntry.from_dict(item)
            for item in items
            if isinstance(item, Mapping)
        ]


def save_exams(
    exams: Sequence[Union[ExamEntry, Mapping[str, Any]]],
    campus_dir: Optional[Union[Path, str]] = None,
) -> Path:
    normalized = [
        e if isinstance(e, ExamEntry) else ExamEntry.from_dict(e)
        for e in exams
    ]
    normalized.sort(
        key=lambda item: (
            item.date or "9999-12-31",
            item.time or "99:99",
            item.course_code,
            item.course_name,
        )
    )
    path = get_exams_path(campus_dir)
    with _CAMPUS_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps([item.to_dict() for item in normalized], ensure_ascii=False, indent=2)
            + "\n",
            encoding="utf-8",
        )
    return path


def load_dining_config(campus_dir: Optional[Union[Path, str]] = None) -> DiningConfig:
    path = get_dining_config_path(campus_dir)
    with _CAMPUS_LOCK:
        if not path.is_file():
            return DiningConfig()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("dining_config.json okunamadı (%s): %s", path, exc)
            return DiningConfig()
        return DiningConfig.from_dict(raw if isinstance(raw, Mapping) else None)


def save_dining_config(
    config: Union[DiningConfig, Mapping[str, Any]],
    campus_dir: Optional[Union[Path, str]] = None,
) -> Path:
    model = (
        config
        if isinstance(config, DiningConfig)
        else DiningConfig.from_dict(config)
    )
    path = get_dining_config_path(campus_dir)
    with _CAMPUS_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(model.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return path


def update_dining_cache(
    menu_text: str,
    *,
    menu_date: Optional[Union[str, date, datetime]] = None,
    url: Optional[str] = None,
    campus_dir: Optional[Union[Path, str]] = None,
) -> DiningConfig:
    """Günlük yemekhane menüsü önbelleğini (ve isteğe bağlı URL'i) günceller."""
    with _CAMPUS_LOCK:
        cfg = load_dining_config(campus_dir)
        if url is not None:
            cfg.url = url.strip()
        if menu_date is None:
            cfg.cached_date = date.today().isoformat()
        else:
            parsed = _parse_date_value(menu_date)
            cfg.cached_date = parsed.isoformat() if parsed else str(menu_date).strip()
        cfg.cached_menu_text = (menu_text or "").strip()
        save_dining_config(cfg, campus_dir)
        return cfg


# ---------------------------------------------------------------------------
# Hazır Yardımcı Fonksiyonlar
# ---------------------------------------------------------------------------


def format_daily_schedule_message(
    target_date: Optional[Union[str, date, datetime]] = None,
    *,
    campus_dir: Optional[Union[Path, str]] = None,
    none_if_empty: bool = False,
) -> Optional[str]:
    """Sabah 07:00 Telegram bildirimi veya sohbet için temiz Türkçe günlük ders listesi üretir."""
    resolved_date: Optional[date] = None
    if target_date is None:
        resolved_date = date.today()
    elif isinstance(target_date, datetime):
        resolved_date = target_date.date()
    elif isinstance(target_date, date):
        resolved_date = target_date
    else:
        norm = _tr_normalize(str(target_date))
        if norm in ("bugun", "today"):
            resolved_date = date.today()
        elif norm in ("yarin", "tomorrow"):
            resolved_date = date.today() + timedelta(days=1)
        elif norm in ("dun", "yesterday"):
            resolved_date = date.today() - timedelta(days=1)
        else:
            resolved_date = _parse_date_value(str(target_date))

    day_key, entries = get_day_schedule(
        resolved_date if resolved_date is not None else target_date,
        campus_dir=campus_dir,
    )
    day_label = WEEKDAY_LABELS_TR[day_key]
    date_header = (
        _format_date_tr(resolved_date) if resolved_date is not None else day_label
    )

    if not entries:
        if none_if_empty:
            return None
        return f"{date_header} günü için kayıtlı ders bulunmuyor."

    lines = [f"{date_header} Ders Programı:"]
    for entry in entries:
        time_part = (
            f"{entry.start_time}-{entry.end_time}"
            if entry.start_time and entry.end_time
            else (entry.start_time or "Saat belirtilmedi")
        )
        course_title = " ".join(
            part for part in (entry.course_code, entry.course_name) if part
        )
        details: List[str] = []
        if entry.room:
            details.append(f"Derslik: {entry.room}")
        if entry.instructor:
            details.append(f"Hoca: {entry.instructor}")
        if entry.notes:
            details.append(entry.notes)
        suffix = f" ({', '.join(details)})" if details else ""
        lines.append(f"- {time_part} | {course_title}{suffix}")
    return "\n".join(lines)


def query_exams(
    course_query: str = "",
    include_past: bool = False,
    *,
    exam_type: str = "",
    reference_date: Optional[date] = None,
    campus_dir: Optional[Union[Path, str]] = None,
) -> List[Dict[str, Any]]:
    """Sınavları tarihe göre sıralı, kalan gün sayısı ve sınav türü etiketiyle döndürür."""
    today = reference_date or date.today()
    exams = load_exams(campus_dir)
    q_norm = _tr_normalize(course_query or "")
    q_compact = q_norm.replace(" ", "")
    type_filter = _normalize_exam_type(exam_type) if exam_type.strip() else ""

    results: List[Dict[str, Any]] = []
    for exam in exams:
        if type_filter and exam.exam_type != type_filter:
            continue
        if q_norm:
            haystack = _tr_normalize(
                " ".join(
                    (
                        exam.course_code,
                        exam.course_name,
                        exam.topics,
                        exam.notes,
                        exam.exam_type,
                    )
                )
            )
            haystack_compact = haystack.replace(" ", "")
            if q_norm not in haystack and q_compact not in haystack_compact:
                continue

        parsed_d = _parse_date_value(exam.date)
        days_remaining: Optional[int] = None
        days_remaining_text = "Tarih belirsiz"
        if parsed_d is not None:
            days_remaining = (parsed_d - today).days
            if days_remaining < 0 and not include_past:
                continue
            if days_remaining == 0:
                days_remaining_text = "Bugün"
            elif days_remaining == 1:
                days_remaining_text = "Yarın"
            elif days_remaining > 1:
                days_remaining_text = f"{days_remaining} gün kaldı"
            else:
                days_remaining_text = f"{abs(days_remaining)} gün geçti"

        item = exam.to_dict()
        item["exam_type_label"] = _EXAM_TYPE_LABELS_TR.get(exam.exam_type, "Sınav")
        item["days_remaining"] = days_remaining
        item["days_remaining_text"] = days_remaining_text
        results.append(item)

    results.sort(
        key=lambda row: (
            str(row.get("date") or "9999-12-31"),
            str(row.get("time") or "99:99"),
            str(row.get("course_code") or ""),
        )
    )
    return results


def _same_course(a: ExamEntry, b: ExamEntry) -> bool:
    if a.course_code and b.course_code:
        return _clean_course_code(a.course_code) == _clean_course_code(b.course_code)
    if a.course_name and b.course_name:
        return _tr_normalize(a.course_name) == _tr_normalize(b.course_name)
    return False


def upsert_exam_from_mail(
    exam_data: Union[ExamEntry, Mapping[str, Any]],
    *,
    source_mail_uid: str = "",
    campus_dir: Optional[Union[Path, str]] = None,
) -> Tuple[ExamEntry, bool]:
    """Mailden yakalanan quiz/sınavı tekrar eklemeden kaydeder.

    Returns:
        ``(kayit, yeni_eklendi_mi)`` ikilisi. Aynı ``source_mail_uid`` veya aynı
        ders + aynı tarih eşleşirse mevcut kaydı günceller ve ``False`` döner.
    """
    payload = dict(exam_data.to_dict() if isinstance(exam_data, ExamEntry) else exam_data)
    if source_mail_uid:
        payload["source_mail_uid"] = source_mail_uid
    payload["source"] = "mail_quiz"
    candidate = ExamEntry.from_dict(payload)

    with _CAMPUS_LOCK:
        exams = load_exams(campus_dir)
        matched_idx: Optional[int] = None
        for idx, existing in enumerate(exams):
            if candidate.source_mail_uid and existing.source_mail_uid == candidate.source_mail_uid:
                matched_idx = idx
                break
            if candidate.date and existing.date == candidate.date and _same_course(existing, candidate):
                matched_idx = idx
                break

        if matched_idx is not None:
            current = exams[matched_idx]
            merged = ExamEntry(
                id=current.id,
                course_code=candidate.course_code or current.course_code,
                course_name=candidate.course_name or current.course_name,
                exam_type=candidate.exam_type if candidate.exam_type != "diger" else current.exam_type,
                date=candidate.date or current.date,
                time=candidate.time or current.time,
                room=candidate.room or current.room,
                topics=candidate.topics or current.topics,
                source="mail_quiz",
                source_mail_uid=candidate.source_mail_uid or current.source_mail_uid,
                notes=candidate.notes or current.notes,
            )
            exams[matched_idx] = merged
            save_exams(exams, campus_dir)
            return merged, False

        exams.append(candidate)
        save_exams(exams, campus_dir)
        return candidate, True


# ---------------------------------------------------------------------------
# Belge / Metinden Gemini Destekli Ayrıştırma
# ---------------------------------------------------------------------------


def _call_campus_gemini(
    system_prompt: str,
    user_prompt: str,
    *,
    model: Optional[str] = None,
) -> str:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY veya GOOGLE_API_KEY tanımlı değil.")

    from google import genai
    from google.genai import types as genai_types

    chosen_model = (
        model
        or os.environ.get("MAMED_CAMPUS_PARSE_MODEL")
        or os.environ.get("MAMED_STANDARD_MODEL")
        or DEFAULT_PARSE_MODEL
    ).strip() or DEFAULT_PARSE_MODEL

    client = genai.Client(api_key=api_key)
    config = genai_types.GenerateContentConfig(
        temperature=0.0,
        max_output_tokens=2048,
        response_mime_type="application/json",
        system_instruction=system_prompt,
    )
    response = client.models.generate_content(
        model=chosen_model,
        contents=user_prompt,
        config=config,
    )
    text = getattr(response, "text", None)
    if not text:
        raise RuntimeError("Gemini boş yanıt döndürdü.")
    return str(text)


def _extract_json_payload(raw_text: str) -> Any:
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        obj_start = cleaned.find("{")
        obj_end = cleaned.rfind("}")
        arr_start = cleaned.find("[")
        arr_end = cleaned.rfind("]")
        if arr_start >= 0 and (obj_start < 0 or arr_start < obj_start) and arr_end > arr_start:
            return json.loads(cleaned[arr_start : arr_end + 1])
        if obj_start >= 0 and obj_end > obj_start:
            return json.loads(cleaned[obj_start : obj_end + 1])
        raise


def _fallback_parse_schedule_from_text(raw_text: str) -> WeeklySchedule:
    days = _empty_days_map()
    current_day: Optional[str] = None
    for raw_line in (raw_text or "").replace("\r\n", "\n").split("\n"):
        line = raw_line.strip(" \t-|•*")
        if not line:
            continue
        norm_line = _tr_normalize(line)

        found_day: Optional[str] = None
        for alias, canonical in _DAY_ALIASES.items():
            if re.match(rf"^{re.escape(alias)}\b", norm_line):
                found_day = canonical
                break
        if found_day is not None:
            current_day = found_day

        time_m = _TIME_RANGE_RE.search(line)
        if not time_m or current_day is None:
            continue

        start_time = f"{int(time_m.group(1)):02d}:{time_m.group(2)}"
        end_time = f"{int(time_m.group(3)):02d}:{time_m.group(4)}"
        after_time = line[time_m.end() :].strip(" :-|")
        parts = [p.strip() for p in re.split(r"\s*[|/]\s*|\s+-\s+", after_time) if p.strip()]
        first_chunk = parts[0] if parts else after_time
        code_m = _COURSE_CODE_RE.search(first_chunk)
        course_code = _clean_course_code(code_m.group(1)) if code_m else ""
        course_name = (
            first_chunk.replace(code_m.group(1), "").strip(" -:")
            if code_m
            else first_chunk
        )
        room = parts[1] if len(parts) > 1 else ""
        instructor = parts[2] if len(parts) > 2 else ""
        if course_code or course_name:
            days[current_day].append(
                ScheduleEntry(
                    course_code=course_code,
                    course_name=course_name or course_code,
                    start_time=start_time,
                    end_time=end_time,
                    room=room,
                    instructor=instructor,
                )
            )
    return WeeklySchedule.from_dict({"days": {k: [e.to_dict() for e in v] for k, v in days.items()}})


def parse_schedule_from_text(
    raw_text: str,
    *,
    model: Optional[str] = None,
    llm_callable: Optional[Callable[[str, str], str]] = None,
    save: bool = False,
    campus_dir: Optional[Union[Path, str]] = None,
) -> WeeklySchedule:
    """Kullanıcının gönderdiği metin veya tablodan ``WeeklySchedule`` çıkarır."""
    system_prompt = (
        "Sen Mamed'in ders programı ayrıştırıcısısın. Verilen metin veya tablodan haftalık "
        "ders programını çıkarıp yalnızca geçerli JSON döndür.\n"
        "Gün anahtarları kesinlikle şunlar olmalı: pazartesi, sali, carsamba, persembe, cuma, cumartesi, pazar.\n"
        "Her ders nesnesi şu alanları içermeli: "
        '{"course_code": "", "course_name": "", "start_time": "HH:MM", "end_time": "HH:MM", '
        '"room": "", "instructor": "", "notes": ""}.\n'
        'Çıktı formatı: {"days": {"pazartesi": [...], ...}}'
    )
    user_prompt = f"Aşağıdaki ders programını JSON şemasına dönüştür:\n\n{raw_text}"

    schedule: Optional[WeeklySchedule] = None
    try:
        raw_response = (
            llm_callable(system_prompt, user_prompt)
            if llm_callable is not None
            else _call_campus_gemini(system_prompt, user_prompt, model=model)
        )
        parsed = _extract_json_payload(raw_response)
        if isinstance(parsed, Mapping):
            schedule = WeeklySchedule.from_dict(parsed)
    except Exception as exc:
        logger.debug("Ders programı Gemini ayrıştırması yedek moda geçti: %s", exc)

    if schedule is None:
        schedule = _fallback_parse_schedule_from_text(raw_text)

    if save:
        save_schedule(schedule, campus_dir)
    return schedule


def _fallback_parse_exams_from_text(
    raw_text: str,
    *,
    reference_year: Optional[int] = None,
) -> List[ExamEntry]:
    yr = reference_year or date.today().year
    exams: List[ExamEntry] = []
    for raw_line in (raw_text or "").replace("\r\n", "\n").split("\n"):
        line = raw_line.strip(" \t-|•*")
        if not line:
            continue
        parsed_d = _parse_date_value(line, reference_year=yr)
        if parsed_d is None:
            continue
        time_m = _SINGLE_TIME_RE.search(line)
        time_str = f"{int(time_m.group(1)):02d}:{time_m.group(2)}" if time_m else ""
        code_m = _COURSE_CODE_RE.search(line)
        course_code = _clean_course_code(code_m.group(1)) if code_m else ""
        exam_type = _normalize_exam_type(line)

        parts = [p.strip() for p in re.split(r"\s*[|/]\s*|\s+-\s+", line) if p.strip()]
        course_name = ""
        room = ""
        for part in parts:
            norm_p = _tr_normalize(part)
            if any(k in norm_p for k in ("derslik", "amfi", "salon", "lab-", "blok")) or re.match(
                r"^[A-ZÇĞİÖŞÜ]-\d{2,4}$", part
            ):
                room = re.sub(r"^(?:derslik|salon)\s*:\s*", "", part, flags=re.IGNORECASE).strip()
            elif code_m and code_m.group(1) in part and not course_name:
                cleaned = part.replace(code_m.group(1), "").strip(" :-")
                if cleaned:
                    course_name = cleaned
        if not course_name and parts:
            course_name = parts[0]

        exams.append(
            ExamEntry(
                id=uuid.uuid4().hex[:12],
                course_code=course_code,
                course_name=course_name or course_code,
                exam_type=exam_type,
                date=parsed_d.isoformat(),
                time=time_str,
                room=room,
                source="manual",
            )
        )
    return exams


def parse_exams_from_text(
    raw_text: str,
    *,
    reference_year: Optional[int] = None,
    model: Optional[str] = None,
    llm_callable: Optional[Callable[[str, str], str]] = None,
    save: bool = False,
    merge_existing: bool = True,
    campus_dir: Optional[Union[Path, str]] = None,
) -> List[ExamEntry]:
    """Kullanıcının gönderdiği metin veya tablodan sınav takvimi çıkarır."""
    yr = reference_year or date.today().year
    system_prompt = (
        "Sen Mamed'in sınav takvimi ayrıştırıcısısın. Verilen metin veya tablodan sınavları "
        "çıkarıp yalnızca geçerli JSON döndür.\n"
        f"Yıl belirtilmemişse varsayılan yıl: {yr}.\n"
        'exam_type değerleri yalnızca: "vize", "final", "quiz", "lab", "butunleme", "diger".\n'
        'Çıktı formatı: {"exams": [{"course_code": "", "course_name": "", "exam_type": "vize", '
        '"date": "YYYY-MM-DD", "time": "HH:MM", "room": "", "topics": "", "notes": ""}]}'
    )
    user_prompt = f"Aşağıdaki sınav bilgilerini JSON şemasına dönüştür:\n\n{raw_text}"

    parsed_exams: Optional[List[ExamEntry]] = None
    try:
        raw_response = (
            llm_callable(system_prompt, user_prompt)
            if llm_callable is not None
            else _call_campus_gemini(system_prompt, user_prompt, model=model)
        )
        payload = _extract_json_payload(raw_response)
        raw_list = (
            payload.get("exams")
            if isinstance(payload, Mapping)
            else (payload if isinstance(payload, list) else None)
        )
        if isinstance(raw_list, list):
            parsed_exams = [
                ExamEntry.from_dict({**item, "source": "manual"})
                for item in raw_list
                if isinstance(item, Mapping)
            ]
    except Exception as exc:
        logger.debug("Sınav takvimi Gemini ayrıştırması yedek moda geçti: %s", exc)

    if parsed_exams is None:
        parsed_exams = _fallback_parse_exams_from_text(raw_text, reference_year=yr)

    if save:
        if merge_existing:
            existing = load_exams(campus_dir)
            combined = list(existing)
            for new_exam in parsed_exams:
                matched = False
                for idx, cur in enumerate(combined):
                    if new_exam.date and cur.date == new_exam.date and _same_course(cur, new_exam):
                        combined[idx] = ExamEntry(
                            id=cur.id,
                            course_code=new_exam.course_code or cur.course_code,
                            course_name=new_exam.course_name or cur.course_name,
                            exam_type=new_exam.exam_type if new_exam.exam_type != "diger" else cur.exam_type,
                            date=new_exam.date,
                            time=new_exam.time or cur.time,
                            room=new_exam.room or cur.room,
                            topics=new_exam.topics or cur.topics,
                            source=cur.source,
                            source_mail_uid=cur.source_mail_uid,
                            notes=new_exam.notes or cur.notes,
                        )
                        matched = True
                        break
                if not matched:
                    combined.append(new_exam)
            save_exams(combined, campus_dir)
        else:
            save_exams(parsed_exams, campus_dir)

    return parsed_exams


__all__ = [
    "DiningConfig",
    "ExamEntry",
    "ExamSource",
    "ExamType",
    "ScheduleEntry",
    "WEEKDAYS_CANONICAL",
    "WEEKDAY_LABELS_TR",
    "WeeklySchedule",
    "format_daily_schedule_message",
    "get_campus_dir",
    "get_day_schedule",
    "get_dining_config_path",
    "get_exams_path",
    "get_schedule_path",
    "load_dining_config",
    "load_exams",
    "load_schedule",
    "normalize_day_key",
    "parse_exams_from_text",
    "parse_schedule_from_text",
    "query_exams",
    "save_dining_config",
    "save_exams",
    "save_schedule",
    "update_dining_cache",
    "upsert_exam_from_mail",
]
