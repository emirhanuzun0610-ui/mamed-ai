"""Mamed sesli komut zekası, SOUL.md karşılama ve onay zili backend testleri."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.server import approval_routes as ar
from openjarvis.server import mamed_modes
from openjarvis.tools.approval_store import (
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_PENDING,
    TIER_HIGH,
    TIER_MEDIUM,
    ApprovalStore,
)


@pytest.fixture
def isolated_mamed_state(tmp_path, monkeypatch):
    """Mamed mod durumunu geçici bir dizine yalıtır."""
    monkeypatch.setattr(mamed_modes, "get_config_dir", lambda: tmp_path)
    return tmp_path


@pytest.fixture
def approval_client(tmp_path):
    """Geçici SQLite onay deposuyla yalıtılmış TestClient döndürür."""
    store = ApprovalStore(db_path=str(tmp_path / "approvals.db"))
    original = ar._store
    ar._store = store
    app = FastAPI()
    app.include_router(ar.router)
    try:
        yield TestClient(app), store
    finally:
        ar._store = original
        store.close()


# ---------------------------------------------------------------------------
# Görev 1: Sesli önek temizleme, mod eşleme ve SOUL.md doğrulamaları
# ---------------------------------------------------------------------------


class TestMamedWakeAndVoiceCommands:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("Mamed", ""),
            ("Mamed!", ""),
            ("Mamed uyan", ""),
            ("Mamed, uyan.", ""),
            ("Memed", ""),
            ("Memed uyan", ""),
            ("Hey Mamed uyan", ""),
            ("Merhaba Mamed, uyan", ""),
            ("Mamed hızlı moda geç", "hızlı moda geç"),
            ("Mamed, derin moda al.", "derin moda al."),
            ("Memed uyan otomatik moda geç", "otomatik moda geç"),
            ("Mamed, Mamed uyan dengeli moda geç", "dengeli moda geç"),
            ("Mamed'e e-posta at", "Mamed'e e-posta at"),
            ("Merhaba, nasılsın?", "Merhaba, nasılsın?"),
        ],
    )
    def test_strip_wake_prefix(self, raw: str, expected: str):
        assert mamed_modes.strip_wake_prefix(raw) == expected

    @pytest.mark.parametrize(
        "phrase",
        [
            "Mamed",
            "Mamed!",
            "Mamed?",
            "Mamed uyan",
            "Memed",
            "Memed uyan",
            "Hey Mamed uyan",
            "Merhaba Mamed, buradayım.",
            "Mamed, buradayım",
        ],
    )
    def test_wake_only_phrases_recognized(self, phrase: str):
        assert mamed_modes.is_wake_only_phrase(phrase) is True
        assert mamed_modes.detect_mode_voice_command(phrase) is None
        assert mamed_modes.detect_voice_mode_command(phrase) is None

    @pytest.mark.parametrize(
        "phrase",
        [
            "Mamed hızlı moda geç",
            "Mamed, bugünkü derslerim ne?",
            "Merhaba",
            "Buradayım",
            "",
        ],
    )
    def test_non_wake_only_phrases(self, phrase: str):
        assert mamed_modes.is_wake_only_phrase(phrase) is False

    @pytest.mark.parametrize(
        ("phrase", "expected_mode"),
        [
            ("Mamed hızlı moda geç", "fast"),
            ("uyan, hızlı moda geç", "fast"),
            ("Memed uyan hızlı moda geç", "fast"),
            ("Mamed, hızlı mod", "fast"),
            ("Mamed hızlıya geç", "fast"),
            ("Hızlı moda geç Mamed", "fast"),
            ("Mamed lütfen basit moda al", "fast"),
            ("Mamed dengeli moda geç", "standard"),
            ("Mamed standart moda al", "standard"),
            ("Mamed normal mod", "standard"),
            ("Mamed derin moda al", "deep"),
            ("Memed uyan, derin moda geç!", "deep"),
            ("Mamed gelişmiş moda geçer misin?", "deep"),
            ("Mamed derine al", "deep"),
            ("Mamed modu derin yap", "deep"),
        ],
    )
    def test_mode_switch_voice_commands(self, phrase: str, expected_mode: str):
        res = mamed_modes.detect_voice_mode_command(phrase)
        assert res is not None
        assert res.get("mode") == expected_mode
        assert isinstance(res.get("reply"), str) and res["reply"]
        assert "Jarvis" not in res["reply"]

    @pytest.mark.parametrize(
        ("phrase", "expected_auto"),
        [
            ("Mamed otomatik moda geç", True),
            ("Mamed otomatik moda al", True),
            ("Memed uyan, otomatik modu aç", True),
            ("Mamed oto moda geç", True),
            ("Mamed otomatik yönlendirmeyi aç", True),
            ("Mamed otomatik mod", True),
            ("Mamed otomatik modu kapat", False),
            ("Mamed otomatik yönlendirmeyi kapat", False),
            ("Mamed otomatik moddan çık", False),
            ("Mamed manuel moda geç", False),
        ],
    )
    def test_auto_route_voice_commands(self, phrase: str, expected_auto: bool):
        res = mamed_modes.detect_voice_mode_command(phrase)
        assert res is not None
        assert res.get("auto_route") is expected_auto
        assert isinstance(res.get("reply"), str) and res["reply"]

    @pytest.mark.parametrize(
        "phrase",
        [
            "Mamed hızlı moda geçince araçlar kapanır mı?",
            "Mamed otomatik moda geçme",
            "Mamed hızlı mod aktif mi?",
            "Mamed derin mod nedir?",
            "Mamed bu konuyu hızlı geç",
            "Mamed bugün hava nasıl?",
        ],
    )
    def test_non_command_questions_and_negations_ignored(self, phrase: str):
        assert mamed_modes.detect_mode_voice_command(phrase) is None

    def test_resolve_effective_mode_persists_voice_commands(self, isolated_mamed_state):
        mode_id, cfg, reply = mamed_modes.resolve_effective_mode(None, "Mamed derin moda al")
        assert mode_id == "deep"
        assert cfg["id"] == "deep"
        assert reply == "Derin Mod etkinleştirildi."
        assert mamed_modes.get_mode_state()["mode"] == "deep"

        mode_id2, _, reply2 = mamed_modes.resolve_effective_mode(None, "Mamed otomatik moda geç")
        assert mode_id2 == "deep"
        assert reply2 == "Otomatik karmaşıklık yönlendirmesi açıldı."
        assert mamed_modes.get_mode_state()["auto_route"] is True

    def test_wake_only_passes_to_llm_and_routes_fast(self, isolated_mamed_state):
        mamed_modes.set_mode_state(mode="standard", auto_route=True)
        for phrase in ("Mamed uyan", "Mamed", "Memed uyan", "Merhaba Mamed, buradayım."):
            mode_id, cfg, reply = mamed_modes.resolve_effective_mode(None, phrase)
            assert reply is None
            assert mode_id == "fast"
            assert "UYANDIRMA KARŞILAMASI" in cfg["system_addendum"]

        # Uyandırma öneki temizlendikten sonra soru işareti korunmalı
        assert mamed_modes.auto_route_mode("Mamed, bugünkü derslerim nedir?") == "standard"
        assert mamed_modes.auto_route_mode("Mamed, mimari tasarla") == "deep"

    def test_soul_md_contains_wake_greeting_and_preserves_existing_rules(self):
        soul_path = Path(__file__).resolve().parent.parent / "configs" / "mamed" / "SOUL.md"
        content = soul_path.read_text(encoding="utf-8")
        assert "Mamed uyan" in content
        assert "Merhaba Mamed, buradayım." in content
        assert "sesli okumaya" in content.lower()
        assert "school_mail_recent" in content
        assert "campus_schedule" in content
        assert "campus_exams" in content
        assert "campus_dining" in content


# ---------------------------------------------------------------------------
# Görev 2: Onay Zili backend akışı ve Türkçe Mamed yanıtları
# ---------------------------------------------------------------------------


class TestMamedApprovalRoutes:
    def test_pending_empty_message_is_turkish_and_mamed_branded(self, approval_client):
        client, _ = approval_client
        resp = client.get("/v1/approvals/pending")
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 0
        assert body["actions"] == []
        assert body["assistant_name"] == "Mamed"
        assert "Mamed" in body["message"]
        assert "Jarvis" not in body["message"]

    def test_pending_returns_all_approval_bell_fields_with_turkish_fallback(self, approval_client):
        client, store = approval_client
        created = store.queue_action(
            action_type="email_send",
            description="   ",
            payload={"tool_name": "gmail_send", "to": "hoca@uni.edu.tr"},
            permission_key="email_send:uni",
            tier="",
        )
        # Boş created_at durumunu da doğrula
        store._conn.execute(
            "UPDATE pending_actions SET created_at = '' WHERE id = ?",
            (created.id,),
        )
        store._conn.commit()

        resp = client.get("/v1/approvals/pending")
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 1
        item = body["actions"][0]

        for required_key in (
            "id",
            "action_type",
            "tool_name",
            "description",
            "tier",
            "risk_tier",
            "risk_tier_label",
            "status",
            "status_label",
            "created_at",
            "expires_at",
        ):
            assert required_key in item
            assert item[required_key], f"{required_key} alanı boş olmamalı"

        assert item["id"] == created.id
        assert item["tool_name"] == "gmail_send"
        assert item["risk_tier"] == "medium"
        assert item["tier"] == "medium"
        assert item["status"] == STATUS_PENDING
        assert "Mamed" in item["description"]
        assert "e-posta gönderme" in item["description"].lower()

    def test_pending_uses_action_type_as_tool_name_fallback_and_preserves_description(
        self, approval_client
    ):
        client, store = approval_client
        store.queue_action(
            action_type="file_delete",
            description="Geçici rapor dosyasını sil",
            payload={"path": "temp.txt"},
            permission_key="file_delete:temp",
            tier=TIER_HIGH,
        )

        item = client.get("/v1/approvals/pending").json()["actions"][0]
        assert item["tool_name"] == "file_delete"
        assert item["description"] == "Geçici rapor dosyasını sil"
        assert item["risk_tier"] == TIER_HIGH
        assert item["risk_tier_label"] == "Yüksek"

    def test_approve_and_deny_404_messages_are_turkish_mamed(self, approval_client):
        client, _ = approval_client
        for action in ("approve", "deny"):
            resp = client.post(f"/v1/approvals/olmayan_id/{action}")
            assert resp.status_code == 404
            detail = resp.json()["detail"]
            assert "Mamed" in detail
            assert "bulunamadı" in detail.lower()
            assert "Action not found" not in detail
            assert "Jarvis" not in detail

    def test_approve_and_deny_success_and_conflict_handling(self, approval_client):
        client, store = approval_client
        a1 = store.queue_action(
            action_type="calendar_create",
            description="",
            payload={},
            permission_key="calendar_create:primary",
            tier=TIER_MEDIUM,
        )
        a2 = store.queue_action(
            action_type="sms_send",
            description="Bilgilendirme mesajı gönder",
            payload={"to": "+905550000000"},
            permission_key="sms_send:contact",
            tier=TIER_HIGH,
        )

        res_ok = client.post(f"/v1/approvals/{a1.id}/approve")
        assert res_ok.status_code == 200
        ok_body = res_ok.json()
        assert ok_body["status"] == STATUS_APPROVED
        assert ok_body["status_label"] == "Onaylandı"
        assert ok_body["assistant_name"] == "Mamed"
        assert "Mamed" in ok_body["message"]

        # Aynı onaylanmış isteği reddetmeye çalışmak 409 Türkçe hata vermeli
        conflict_res = client.post(f"/v1/approvals/{a1.id}/deny")
        assert conflict_res.status_code == 409
        assert "Mamed" in conflict_res.json()["detail"]

        res_deny = client.post(f"/v1/approvals/{a2.id}/deny")
        assert res_deny.status_code == 200
        deny_body = res_deny.json()
        assert deny_body["status"] == STATUS_DENIED
        assert deny_body["status_label"] == "Reddedildi"
        assert deny_body["assistant_name"] == "Mamed"
        assert "Mamed" in deny_body["message"]

    def test_expired_action_cannot_be_approved_or_denied(self, approval_client):
        client, store = approval_client
        expired = store.queue_action(
            action_type="file_write",
            description="Süresi dolacak işlem",
            payload={},
            permission_key="file_write:test",
            tier=TIER_MEDIUM,
        )
        store._conn.execute(
            "UPDATE pending_actions SET expires_at = ? WHERE id = ?",
            ("2000-01-01T00:00:00+00:00", expired.id),
        )
        store._conn.commit()

        resp = client.post(f"/v1/approvals/{expired.id}/approve")
        assert resp.status_code == 409
        assert "süresi dolmuş" in resp.json()["detail"].lower()
