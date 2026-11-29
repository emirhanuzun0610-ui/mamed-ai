"""Kampus yemekhane HTML parser, zamanlayici, mailden quiz kaydi ve REST API testleri."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from openjarvis.intelligence.campus_store import load_exams, save_schedule  # noqa: E402
from openjarvis.intelligence.school_mail_analyzer import SchoolMailDecision  # noqa: E402
from openjarvis.server.campus_dining import (  # noqa: E402
    fetch_daily_dining_menu,
    parse_gazi_mediko_html,
)
from openjarvis.server.campus_routes import campus_router  # noqa: E402
from openjarvis.server.school_mail_watcher import (  # noqa: E402
    ImapIdleWatcher,
    SchoolMailConfig,
    SchoolMailStateStore,
)
import mamed_campus_scheduler  # noqa: E402


SAMPLE_GAZI_HTML = """
<html><body>
<table>
  <tbody>
    <tr>
      <td>2 Kasım 2026 Pazartesi</td>
      <td>3 Kasım 2026 Salı</td>
      <td>4 Kasım 2026 &Ccedil;arşamba</td>
      <td>5 Kasım 2026 Perşembe</td>
      <td>6 Kasım 2026 Cuma</td>
    </tr>
    <tr>
      <td>Mercimek &Ccedil;orbası</td>
      <td>Yayla &Ccedil;orbası</td>
      <td>Tarhana &Ccedil;orbası</td>
      <td>Kafkas &Ccedil;orbası</td>
      <td>Ezogelin &Ccedil;orbası</td>
    </tr>
    <tr>
      <td>Tas Kebabı</td>
      <td>Etli Taze Fas&uuml;lye</td>
      <td>Bolu Kebabı&nbsp;</td>
      <td>Tavuk Baget</td>
      <td>Yoğurtlu Tire K&ouml;fte</td>
    </tr>
    <tr>
      <td>*Etsiz Patates</td>
      <td>*Etsiz Taze Fas&uuml;lye</td>
      <td>*Etsiz Nohut</td>
      <td>*Etsiz Kabak</td>
      <td>*Etsiz Kuru Fas&uuml;lye</td>
    </tr>
    <tr>
      <td>Kalori: 1120</td>
      <td>Kalori: 1050</td>
      <td>Kalori: 1100</td>
      <td>Kalori: 980</td>
      <td>Kalori: 1090</td>
    </tr>
  </tbody>
</table>
</body></html>
"""


def test_parse_gazi_mediko_html_weekday_and_weekend(tmp_path: Path):
    items = parse_gazi_mediko_html(SAMPLE_GAZI_HTML, date(2026, 11, 4))
    assert items == ["Tarhana Çorbası", "Bolu Kebabı", "*Etsiz Nohut", "Kalori: 1100"]

    res_wknd = fetch_daily_dining_menu(
        target_date=date(2026, 11, 7),
        campus_dir=tmp_path,
        html_override=SAMPLE_GAZI_HTML,
    )
    assert res_wknd["available"] is False
    assert res_wknd["items"] == []

    res_ok = fetch_daily_dining_menu(
        target_date=date(2026, 11, 2),
        campus_dir=tmp_path,
        html_override=SAMPLE_GAZI_HTML,
    )
    assert res_ok["available"] is True
    assert "Mercimek Çorbası" in res_ok["menu_text"]


def test_scheduler_sends_once_at_0700_and_1100(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    campus_dir = tmp_path / "campus"
    save_schedule(
        {
            "days": {
                "pazartesi": [
                    {
                        "course_code": "ME309",
                        "course_name": "HEAT TRANSFER",
                        "start_time": "13:30",
                        "end_time": "15:20",
                    }
                ]
            }
        },
        campus_dir=campus_dir,
    )

    sent_messages: list[str] = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "dummy:token")
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", "12345")
    monkeypatch.setattr(
        mamed_campus_scheduler,
        "send_telegram_notification",
        lambda token, chats, text: (sent_messages.append(text) or True, None),
    )
    monkeypatch.setattr(
        mamed_campus_scheduler,
        "fetch_daily_dining_menu",
        lambda **kwargs: {
            "available": True,
            "menu_text": "2 Kasım 2026 Gazi Yemekhane Menüsü:\n- Mercimek Çorbası",
        },
    )

    tz = ZoneInfo("Europe/Istanbul")
    # 07:05 Pazartesi -> ders programi gonderilmeli
    r1 = mamed_campus_scheduler.run_scheduler_tick(
        datetime(2026, 11, 2, 7, 5, tzinfo=tz),
        campus_dir=campus_dir,
    )
    assert r1["schedule"]["sent"] is True
    assert len(sent_messages) == 1

    # 07:10 ayni gun -> tekrar gonderilmemeli
    r2 = mamed_campus_scheduler.run_scheduler_tick(
        datetime(2026, 11, 2, 7, 10, tzinfo=tz),
        campus_dir=campus_dir,
    )
    assert "schedule" not in r2
    assert len(sent_messages) == 1

    # 11:02 ayni gun -> yemekhane gonderilmeli
    r3 = mamed_campus_scheduler.run_scheduler_tick(
        datetime(2026, 11, 2, 11, 2, tzinfo=tz),
        campus_dir=campus_dir,
    )
    assert r3["dining"]["sent"] is True
    assert len(sent_messages) == 2


def test_watcher_upserts_quiz_from_professor_mail(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))

    class FakeClient:
        def uid(self, cmd: str, uid_str: str, what: str):
            raw = (
                b"From: Prof. Dr. Test Hoca <test.hoca@gazi.edu.tr>\r\n"
                b"Subject: ME301 Quiz\r\n"
                b"Message-ID: <quiz-101@gazi.edu.tr>\r\n\r\n"
                b"Quiz 2026-12-05 saat 10:00'da yapilacaktir."
            )
            return "OK", [(b"101 (BODY[] {100})", raw)]

    def fake_analyzer(**kwargs):
        return SchoolMailDecision(
            is_professor=True,
            professor_name="Test Hoca",
            category="hoca",
            summary="ME301 quiz 2026-12-05 10:00'da.",
            formatted_notification="Test Hoca hoca mail attı: ME301 quiz 2026-12-05 10:00'da.",
            reason="Ders quiz duyurusu",
            is_quiz_or_extra_exam=True,
            detected_exam={
                "course_code": "ME301",
                "course_name": "FLUID MECHANICS I",
                "exam_type": "quiz",
                "date": "2026-12-05",
                "time": "10:00",
                "room": "MÜH-MAK-201",
            },
        )

    cfg = SchoolMailConfig(
        imap_host="imap.gazi.edu.tr",
        imap_port=993,
        username="u@gazi.edu.tr",
        password="p",
        telegram_bot_token="tok",
        telegram_chat_ids=("111",),
    )
    watcher = ImapIdleWatcher(
        config=cfg,
        state_store=SchoolMailStateStore(tmp_path / "state.json"),
        analyzer=fake_analyzer,
        telegram_sender=lambda t, c, m: (True, None),
        store_recorder=lambda *a, **kw: None,
    )
    state = watcher.state_store.load()
    res = watcher._process_single_uid(FakeClient(), 101, "1", state)
    assert res["status"] == "professor"

    exams = load_exams(tmp_path / "campus")
    assert len(exams) == 1
    assert exams[0].exam_type == "quiz"
    assert exams[0].source == "mail_quiz"
    assert exams[0].course_code == "ME301"


def test_campus_routes_crud(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    app = FastAPI()
    app.include_router(campus_router)
    client = TestClient(app)

    r_put = client.put(
        "/v1/mamed/campus/schedule",
        json={
            "days": {
                "sali": [
                    {"course_code": "ME301", "course_name": "FLUID", "start_time": "11:30", "end_time": "12:20"}
                ]
            }
        },
    )
    assert r_put.status_code == 200
    assert len(r_put.json()["days"]["sali"]) == 1

    r_ex_put = client.put(
        "/v1/mamed/campus/exams",
        json={
            "exams": [
                {"course_code": "ME309", "course_name": "HEAT", "exam_type": "vize", "date": "2026-12-10", "time": "10:00"}
            ]
        },
    )
    assert r_ex_put.status_code == 200
    assert len(r_ex_put.json()["exams"]) == 1

    r_ex_get = client.get("/v1/mamed/campus/exams")
    assert r_ex_get.status_code == 200
    assert r_ex_get.json()["exams"][0]["course_code"] == "ME309"


def test_live_context_refreshes_stale_dining_cache(tmp_path: Path, monkeypatch):
    from datetime import date as date_cls
    from openjarvis.intelligence.campus_store import DiningConfig, save_dining_config
    from openjarvis.server import campus_dining, mamed_modes

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    mamed_modes._DINING_MISS_COOLDOWN.clear()
    save_dining_config(
        DiningConfig(
            url="https://mediko.gazi.edu.tr/view/page/20412/yemek-listesi",
            cached_date="2020-01-01",
            cached_menu_text="Eski menü",
        ),
        tmp_path / "campus",
    )

    called_dates = []

    def fake_fetch(target_date=None, **kwargs):
        called_dates.append(target_date)
        return {
            "available": True,
            "date": target_date.isoformat() if target_date else "",
            "menu_text": "30 Kasım 2026 Gazi Yemekhane Menüsü:\n- Ezogelin Çorbası\n- Ayran",
            "items": ["Ezogelin Çorbası", "Ayran"],
            "cached": False,
            "reason": "",
        }

    monkeypatch.setattr(campus_dining, "fetch_daily_dining_menu", fake_fetch)
    ctx = mamed_modes.build_campus_live_context()
    assert len(called_dates) == 1
    assert isinstance(called_dates[0], date_cls)
    assert "Ezogelin Çorbası" in ctx
    assert "Eski menü" not in ctx
