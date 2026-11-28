"""Gazi Universitesi Mediko yemek listesi cekici ve ayrıştırıcı modül."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import html as html_lib
from html.parser import HTMLParser
import logging
import os
from pathlib import Path
import re
import unicodedata
from typing import Any, Dict, List, Optional, Union
from zoneinfo import ZoneInfo

import httpx

from openjarvis.intelligence.campus_store import (
    load_dining_config,
    update_dining_cache,
)

logger = logging.getLogger("mamed.campus_dining")

DEFAULT_DINING_URL = "https://mediko.gazi.edu.tr/view/page/20412/yemek-listesi"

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

_TR_LOWER_MAP = str.maketrans({"I": "ı", "İ": "i"})
_TR_ASCII_MAP = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
_DATE_CELL_RE = re.compile(
    r"\b(\d{1,2})\s+(ocak|subat|mart|nisan|mayis|haziran|temmuz|"
    r"agustos|eylul|ekim|kasim|aralik)\s+(20\d{2})\b",
    re.IGNORECASE,
)


def _istanbul_today() -> date:
    try:
        return datetime.now(ZoneInfo("Europe/Istanbul")).date()
    except Exception:
        return datetime.now(timezone(timedelta(hours=3))).date()


def _norm_tr(text: str) -> str:
    lowered = (text or "").translate(_TR_LOWER_MAP).lower().translate(_TR_ASCII_MAP)
    cleaned = "".join(
        ch for ch in unicodedata.normalize("NFKD", lowered) if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", cleaned).strip()


def _clean_cell_text(raw: str) -> str:
    text = html_lib.unescape(raw or "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


class _TableExtractor(HTMLParser):
    """HTML icindeki tum <table> satir/hucre matrislerini cikarir."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: List[List[List[str]]] = []
        self._in_table = 0
        self._cur_table: List[List[str]] = []
        self._in_row = False
        self._cur_row: List[str] = []
        self._in_cell = False
        self._cell_parts: List[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t == "table":
            if self._in_table == 0:
                self._cur_table = []
            self._in_table += 1
        elif t == "tr" and self._in_table == 1:
            self._in_row = True
            self._cur_row = []
        elif t in ("td", "th") and self._in_table == 1 and self._in_row:
            self._in_cell = True
            self._cell_parts = []
        elif t == "br" and self._in_cell:
            self._cell_parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("td", "th") and self._in_cell:
            self._in_cell = False
            self._cur_row.append(_clean_cell_text("".join(self._cell_parts)))
            self._cell_parts = []
        elif t == "tr" and self._in_row:
            self._in_row = False
            if self._cur_row:
                self._cur_table.append(self._cur_row)
            self._cur_row = []
        elif t == "table" and self._in_table > 0:
            self._in_table -= 1
            if self._in_table == 0 and self._cur_table:
                self.tables.append(self._cur_table)
                self._cur_table = []

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_parts.append(data)


def _extract_cell_date(cell_text: str) -> Optional[date]:
    norm = _norm_tr(cell_text)
    m = _DATE_CELL_RE.search(norm)
    if not m:
        return None
    day_num = int(m.group(1))
    month_num = _MONTH_NAME_TO_NUM.get(m.group(2).lower())
    year_num = int(m.group(3))
    if not month_num:
        return None
    try:
        return date(year_num, month_num, day_num)
    except ValueError:
        return None


def parse_gazi_mediko_html(html_text: str, target_date: date) -> List[str]:
    """Gazi Mediko haftalik 5 sutunlu HTML tablosundan hedef gunun yemeklerini cikarir."""
    extractor = _TableExtractor()
    extractor.feed(html_text or "")
    extractor.close()

    for table in extractor.tables:
        for row_idx, row in enumerate(table):
            for col_idx, cell in enumerate(row):
                parsed_d = _extract_cell_date(cell)
                if parsed_d != target_date:
                    continue

                items: List[str] = []
                for next_row in table[row_idx + 1 :]:
                    # Yeni bir haftanin tarih basligi satirina gelince dur
                    if any(_extract_cell_date(c) is not None for c in next_row):
                        break
                    if col_idx >= len(next_row):
                        continue
                    val = next_row[col_idx].strip()
                    if not val or val in ("-", "—", "*"):
                        continue
                    items.append(val)
                if items:
                    return items
    return []


def format_dining_menu_text(target_date: date, items: List[str]) -> str:
    month_name = _MONTHS_TR.get(target_date.month, str(target_date.month))
    header = f"{target_date.day} {month_name} {target_date.year} Gazi Yemekhane Menüsü:"
    lines = [header]
    for item in items:
        lines.append(f"- {item}")
    return "\n".join(lines)


def fetch_daily_dining_menu(
    target_date: Optional[date] = None,
    *,
    url: Optional[str] = None,
    force_refresh: bool = False,
    campus_dir: Optional[Union[Path, str]] = None,
    html_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Hedef gunun okul yemekhanesi menusunu getirir ve gun ici onbellege alir."""
    resolved_date = target_date or _istanbul_today()
    date_iso = resolved_date.isoformat()
    cfg = load_dining_config(campus_dir)
    target_url = (
        (url or "").strip()
        or cfg.url.strip()
        or os.environ.get("SCHOOL_DINING_URL", "").strip()
        or DEFAULT_DINING_URL
    )

    if (
        not force_refresh
        and html_override is None
        and cfg.cached_date == date_iso
        and cfg.cached_menu_text
    ):
        cached_items = [
            line[2:].strip()
            for line in cfg.cached_menu_text.splitlines()[1:]
            if line.strip().startswith("- ")
        ]
        return {
            "available": True,
            "date": date_iso,
            "url": target_url,
            "items": cached_items,
            "menu_text": cfg.cached_menu_text,
            "cached": True,
            "reason": "",
        }

    if html_override is not None:
        html_body = html_override
    else:
        try:
            resp = httpx.get(
                target_url,
                timeout=15.0,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (compatible; MamedCampus/1.0)"},
            )
            resp.raise_for_status()
            html_body = resp.text
        except Exception as exc:
            logger.warning("Yemekhane sayfasi cekilemedi (%s): %s", target_url, exc)
            return {
                "available": False,
                "date": date_iso,
                "url": target_url,
                "items": [],
                "menu_text": "",
                "cached": False,
                "reason": f"Yemekhane sayfasına ulaşılamadı: {exc}",
            }

    items = parse_gazi_mediko_html(html_body, resolved_date)
    if not items:
        return {
            "available": False,
            "date": date_iso,
            "url": target_url,
            "items": [],
            "menu_text": "",
            "cached": False,
            "reason": "Bugün için yayınlanmış yemek menüsü bulunmuyor.",
        }

    menu_text = format_dining_menu_text(resolved_date, items)
    try:
        update_dining_cache(
            menu_text,
            menu_date=date_iso,
            url=target_url,
            campus_dir=campus_dir,
        )
    except Exception as exc:
        logger.debug("Yemekhane onbellegi guncellenemedi: %s", exc)

    return {
        "available": True,
        "date": date_iso,
        "url": target_url,
        "items": items,
        "menu_text": menu_text,
        "cached": False,
        "reason": "",
    }


__all__ = [
    "DEFAULT_DINING_URL",
    "fetch_daily_dining_menu",
    "format_dining_menu_text",
    "parse_gazi_mediko_html",
]
