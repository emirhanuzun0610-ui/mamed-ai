"""Kampüs Asistanı depolama, ayrıştırma ve Mamed araçları için pytest testleri."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from openjarvis.agents.tool_resolver import ensure_registries_populated
from openjarvis.core.registry import ToolRegistry
from openjarvis.intelligence.campus_store import (
    DiningConfig,
    ExamEntry,
    ScheduleEntry,
    WeeklySchedule,
    format_daily_schedule_message,
    get_campus_dir,
    get_day_schedule,
    load_dining_config,
    load_exams,
    load_schedule,
    normalize_day_key,
    parse_exams_from_text,
    parse_schedule_from_text,
    query_exams,
    save_dining_config,
    save_exams,
    save_schedule,
    update_dining_cache,
    upsert_exam_from_mail,
)
from openjarvis.tools.campus_tools import (
    CampusDiningTool,
    CampusExamsTool,
    CampusScheduleTool,
)


def test_schedule_roundtrip_and_turkish_day_normalization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    assert get_campus_dir() == (tmp_path / "campus").resolve()

    schedule = WeeklySchedule.from_dict(
        {
            "Çarşamba": [
                {
                    "course_code": "ME 303",
                    "course_name": "Termodinamik",
                    "start_time": "10:30",
                    "end_time": "12:20",
                    "room": "M-204",
                    "instructor": "Prof. Dr. Ahmet Yılmaz",
                },
                {
                    "course_code": "BM 204",
                    "course_name": "Veri Yapıları",
                    "start_time": "08:30",
                    "end_time": "10:20",
                    "room": "B-101",
                    "instructor": "Doç. Dr. Ayşe Demir",
                },
            ]
        }
    )
    save_schedule(schedule)
    loaded = load_schedule()

    day_key, entries = get_day_schedule("Çarşamba")
    assert day_key == "carsamba"
    assert [e.course_code for e in entries] == ["BM204", "ME303"]
    assert entries[0].start_time == "08:30"
    assert loaded.days["carsamba"][1].room == "M-204"

    # Göreceli gün ve tarih desteği
    ref = date(2026, 11, 24)  # Salı
    assert normalize_day_key("bugün", reference_date=ref) == "sali"
    assert normalize_day_key("yarın", reference_date=ref) == "carsamba"
    assert normalize_day_key("2026-11-26", reference_date=ref) == "persembe"

    # Sabah 07:00 günlük mesaj formatı
    msg = format_daily_schedule_message(date(2026, 11, 25))
    assert msg is not None
    assert "25 Kasım 2026 Çarşamba" in msg
    assert "08:30-10:20 | BM204 Veri Yapıları" in msg
    assert "10:30-12:20 | ME303 Termodinamik" in msg

    # Boş gün davranışı
    assert format_daily_schedule_message(date(2026, 11, 29), none_if_empty=True) is None
    empty_msg = format_daily_schedule_message(date(2026, 11, 29), none_if_empty=False)
    assert empty_msg is not None and "bulunmuyor" in empty_msg


def test_query_exams_ordering_filtering_and_days_remaining(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    ref = date(2026, 11, 20)
    save_exams(
        [
            ExamEntry(
                id="e-past",
                course_code="ME101",
                course_name="Statik",
                exam_type="vize",
                date="2026-11-10",
                time="10:00",
                room="A-101",
            ),
            ExamEntry(
                id="e-later",
                course_code="ME303",
                course_name="Termodinamik",
                exam_type="vize",
                date="2026-11-25",
                time="14:00",
                room="M-201",
                topics="1-4. üniteler",
            ),
            ExamEntry(
                id="e-soon",
                course_code="BM204",
                course_name="Veri Yapıları",
                exam_type="quiz",
                date="2026-11-21",
                time="09:30",
                room="B-102",
                source="mail_quiz",
            ),
        ]
    )

    upcoming = query_exams(reference_date=ref)
    assert [e["id"] for e in upcoming] == ["e-soon", "e-later"]
    assert upcoming[0]["exam_type_label"] == "Quiz"
    assert upcoming[0]["days_remaining"] == 1
    assert upcoming[0]["days_remaining_text"] == "Yarın"
    assert upcoming[1]["exam_type_label"] == "Vize"
    assert upcoming[1]["days_remaining"] == 5
    assert upcoming[1]["days_remaining_text"] == "5 gün kaldı"

    me303 = query_exams(course_query="ME303", reference_date=ref)
    assert len(me303) == 1
    assert me303[0]["course_code"] == "ME303"

    quizzes = query_exams(exam_type="quiz", reference_date=ref)
    assert len(quizzes) == 1
    assert quizzes[0]["id"] == "e-soon"

    with_past = query_exams(include_past=True, reference_date=ref)
    assert [e["id"] for e in with_past] == ["e-past", "e-soon", "e-later"]
    assert with_past[0]["days_remaining_text"] == "10 gün geçti"


def test_upsert_exam_from_mail_prevents_duplicates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))

    first, created1 = upsert_exam_from_mail(
        {
            "course_code": "ME303",
            "course_name": "Termodinamik",
            "exam_type": "quiz",
            "date": "2026-12-03",
            "time": "10:00",
            "room": "M-105",
            "topics": "Entropi",
        },
        source_mail_uid="uid-1001",
    )
    assert created1 is True
    assert first.source == "mail_quiz"

    # Aynı source_mail_uid ile tekrar gelirse yeni kayıt açmamalı
    second, created2 = upsert_exam_from_mail(
        {
            "course_code": "ME303",
            "course_name": "Termodinamik",
            "exam_type": "quiz",
            "date": "2026-12-03",
            "time": "10:30",
            "room": "M-106",
            "topics": "Entropi ve Çevrimler",
        },
        source_mail_uid="uid-1001",
    )
    assert created2 is False
    assert second.id == first.id
    assert second.time == "10:30"
    assert second.room == "M-106"

    # Farklı UID ama aynı ders + aynı tarih gelirse yine güncelleme yapmalı
    third, created3 = upsert_exam_from_mail(
        {
            "course_code": "ME 303",
            "course_name": "Termodinamik",
            "exam_type": "quiz",
            "date": "2026-12-03",
            "room": "M-200",
        },
        source_mail_uid="uid-1002",
    )
    assert created3 is False
    assert third.id == first.id
    assert len(load_exams()) == 1


def test_parse_schedule_and_exams_with_llm_and_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    # Mock Gemini ile ders programı ayrıştırma + kaydetme
    mock_sched_json = json.dumps(
        {
            "days": {
                "pazartesi": [
                    {
                        "course_code": "ME303",
                        "course_name": "Termodinamik",
                        "start_time": "09:00",
                        "end_time": "10:50",
                        "room": "M-101",
                        "instructor": "Prof. Dr. Ahmet Yılmaz",
                    }
                ]
            }
        },
        ensure_ascii=False,
    )
    sched = parse_schedule_from_text(
        "Pazartesi 09:00-10:50 ME303 Termodinamik",
        llm_callable=lambda s, u: mock_sched_json,
        save=True,
    )
    assert len(sched.days["pazartesi"]) == 1
    assert load_schedule().days["pazartesi"][0].course_code == "ME303"

    # Yedek regex ayrıştırıcı ile ders programı ve sınav takvimi
    fallback_sched = parse_schedule_from_text(
        "Salı\n13:30-15:20 BM204 Veri Yapıları | B-202 | Doç. Dr. Ayşe Demir"
    )
    assert len(fallback_sched.days["sali"]) == 1
    assert fallback_sched.days["sali"][0].course_code == "BM204"
    assert fallback_sched.days["sali"][0].room == "B-202"

    fallback_exams = parse_exams_from_text(
        "ME303 Termodinamik Vize | 12.12.2026 | 14:00 | Derslik: M-301\n"
        "BM204 Veri Yapıları Quiz | 15.12.2026 | 10:00 | B-104",
        reference_year=2026,
        save=True,
    )
    assert len(fallback_exams) == 2
    assert load_exams()[0].exam_type == "vize"
    assert load_exams()[1].exam_type == "quiz"


def test_dining_config_and_campus_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    ensure_registries_populated()
    for name in ("campus_schedule", "campus_exams", "campus_dining"):
        assert ToolRegistry.contains(name)

    default_cfg = load_dining_config()
    assert default_cfg.notify_hour == 11
    assert default_cfg.notify_minute == 0

    save_dining_config(DiningConfig(url="https://sks.gazi.edu.tr/yemek", notify_hour=11, notify_minute=0))
    today_iso = date.today().isoformat()
    update_dining_cache("Mercimek Çorbası, Orman Kebabı, Pilav, Ayran", menu_date=today_iso)

    save_schedule(
        WeeklySchedule.from_dict(
            {
                normalize_day_key("bugün"): [
                    ScheduleEntry(
                        course_code="ME303",
                        course_name="Termodinamik",
                        start_time="10:00",
                        end_time="11:50",
                        room="M-204",
                    )
                ]
            }
        )
    )
    tomorrow_iso = (date.today() + timedelta(days=1)).isoformat()
    upsert_exam_from_mail(
        {
            "course_code": "ME303",
            "course_name": "Termodinamik",
            "exam_type": "quiz",
            "date": tomorrow_iso,
            "time": "10:00",
            "room": "M-204",
        },
        source_mail_uid="uid-quiz-1",
    )

    sched_res = CampusScheduleTool().execute(day="bugün")
    assert sched_res.success is True
    assert "ME303 Termodinamik" in sched_res.content

    week_res = CampusScheduleTool().execute(day="hafta")
    assert week_res.success is True
    assert week_res.metadata["count"] == 1

    exams_res = CampusExamsTool().execute(course_query="ME303")
    assert exams_res.success is True
    assert "[Quiz]" in exams_res.content
    assert "Yarın" in exams_res.content

    dining_res = CampusDiningTool().execute()
    assert dining_res.success is True
    assert dining_res.metadata["is_fresh"] is True
    assert "Mercimek Çorbası" in dining_res.content
