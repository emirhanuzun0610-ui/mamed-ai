"""Mamed bulut STT (Gemini fallback) ve /v1/models Gemini önceliklendirme testleri."""

from __future__ import annotations

import base64
import io
import json
import wave
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.core.config import JarvisConfig
from openjarvis.engine.multi import MultiEngine
from openjarvis.server.api_routes import speech_router
from openjarvis.server.app import create_app
from openjarvis.server.gemini_stt import (
    DEFAULT_STT_MODEL,
    FALLBACK_STT_MODEL,
    GeminiSpeechBackend,
    resolve_audio_mime_type,
)
from openjarvis.speech._stubs import TranscriptionResult


def _make_wav_bytes(duration_seconds: float = 0.25, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    n_frames = int(sample_rate * duration_seconds)
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


def _make_mock_engine(models: list[str], *, engine_id: str = "mock", is_cloud: bool = False):
    engine = MagicMock()
    engine.engine_id = engine_id
    engine.is_cloud = is_cloud
    engine.health.return_value = True
    engine.list_models.return_value = models
    return engine


def _test_config() -> JarvisConfig:
    cfg = JarvisConfig()
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.enabled = False
    return cfg


def _speech_app(speech_backend=None) -> FastAPI:
    app = FastAPI()
    app.state.speech_backend = speech_backend
    app.include_router(speech_router)
    return app


class TestGeminiSpeechBackend:
    def test_health_reflects_gemini_api_key(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        backend = GeminiSpeechBackend()
        assert backend.backend_id == "gemini-cloud"
        assert backend.health() is False
        assert backend.last_error() is not None

        monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
        assert backend.health() is True
        assert backend.last_error() is None

    @pytest.mark.parametrize(
        "audio_format,expected_mime",
        [
            ("webm", "audio/webm"),
            (".webm", "audio/webm"),
            ("audio/webm;codecs=opus", "audio/webm"),
            ("wav", "audio/wav"),
            ("ogg", "audio/ogg"),
            ("mp3", "audio/mp3"),
        ],
    )
    def test_transcribe_formats_and_turkish_prompt(self, monkeypatch, audio_format, expected_mime):
        monkeypatch.setenv("GEMINI_API_KEY", "secret-gemini-key")
        monkeypatch.delenv("MAMED_STT_MODEL", raising=False)

        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["headers"] = dict(request.headers)
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {"parts": [{"text": "Merhaba Mamed, nasılsın?"}]},
                            "avgLogprobs": -0.05,
                        }
                    ]
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        backend = GeminiSpeechBackend(http_client=client)
        payload_bytes = _make_wav_bytes(0.5) if "wav" in audio_format else b"fake-audio-bytes"

        result = backend.transcribe(
            payload_bytes,
            format=audio_format,
            language="tr",
            hotwords="Mamed, Mamed uyan",
        )

        assert isinstance(result, TranscriptionResult)
        assert result.text == "Merhaba Mamed, nasılsın?"
        assert result.language == "tr"
        assert result.confidence is not None and 0.9 < result.confidence <= 1.0
        if "wav" in audio_format:
            assert result.duration_seconds == pytest.approx(0.5, rel=0.01)
        else:
            assert result.duration_seconds == 0.0

        assert f"models/{DEFAULT_STT_MODEL}:generateContent" in str(captured["url"])
        # API key header'da taşınmalı, URL query parametresine sızmamalı
        assert "secret-gemini-key" not in str(captured["url"])
        assert captured["headers"]["x-goog-api-key"] == "secret-gemini-key"

        body = captured["body"]
        parts = body["contents"][0]["parts"]
        assert "Türkçe" in parts[0]["text"]
        assert "Mamed, Mamed uyan" in parts[0]["text"]
        inline_data = parts[1]["inlineData"]
        assert inline_data["mimeType"] == expected_mime
        assert base64.b64decode(inline_data["data"]) == payload_bytes

    def test_uses_mamed_stt_model_env_and_falls_back_on_404(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "test-key")
        monkeypatch.setenv("MAMED_STT_MODEL", FALLBACK_STT_MODEL)

        called_urls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            called_urls.append(str(request.url))
            if FALLBACK_STT_MODEL in str(request.url):
                return httpx.Response(
                    404,
                    json={"error": {"message": "Model not found"}},
                )
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": "Yedek model çalıştı"}]}}]},
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        backend = GeminiSpeechBackend(http_client=client)

        result = backend.transcribe(b"ogg-audio", format="ogg", language="tr")

        assert result.text == "Yedek model çalıştı"
        assert len(called_urls) == 2
        assert f"models/{FALLBACK_STT_MODEL}:generateContent" in called_urls[0]
        assert f"models/{DEFAULT_STT_MODEL}:generateContent" in called_urls[1]

    def test_empty_audio_and_missing_key_edge_cases(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        backend = GeminiSpeechBackend()
        with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
            backend.transcribe(b"audio", format="webm")

        monkeypatch.setenv("GEMINI_API_KEY", "test-key")
        empty_res = backend.transcribe(b"", format="webm", language="tr")
        assert empty_res.text == ""
        assert empty_res.language == "tr"
        assert empty_res.duration_seconds == 0.0

    def test_resolve_audio_mime_type_variants(self):
        assert resolve_audio_mime_type("webm") == "audio/webm"
        assert resolve_audio_mime_type("wav") == "audio/wav"
        assert resolve_audio_mime_type("ogg") == "audio/ogg"
        assert resolve_audio_mime_type("mp3") == "audio/mp3"


class TestSpeechRoutesGeminiFallback:
    def test_health_and_transcribe_without_backend_and_without_key(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        client = TestClient(_speech_app(None))

        health_resp = client.get("/v1/speech/health")
        assert health_resp.status_code == 200
        assert health_resp.json()["available"] is False

        transcribe_resp = client.post(
            "/v1/speech/transcribe",
            files={"file": ("ses.webm", b"webm-bytes", "audio/webm")},
        )
        assert transcribe_resp.status_code == 501

    def test_oracle_cloud_none_backend_uses_gemini_fallback(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "oracle-gemini-key")

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            mime = body["contents"][0]["parts"][1]["inlineData"]["mimeType"]
            assert mime == "audio/webm"
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": "Buluttan selam"}]}}]},
            )

        fake_client = httpx.Client(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(
            "openjarvis.server.gemini_stt.GeminiSpeechBackend._post_generate_content",
            lambda self, model_name, api_key, payload: fake_client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
                json=payload,
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            ),
        )

        client = TestClient(_speech_app(None))

        health_resp = client.get("/v1/speech/health")
        assert health_resp.status_code == 200
        assert health_resp.json() == {"available": True, "backend": "gemini-cloud"}

        transcribe_resp = client.post(
            "/v1/speech/transcribe",
            files={"file": ("kayit.webm", b"fake-webm-data", "audio/webm")},
            data={"language": "tr"},
        )
        assert transcribe_resp.status_code == 200
        assert transcribe_resp.json()["text"] == "Buluttan selam"
        assert transcribe_resp.json()["language"] == "tr"

    def test_pc_healthy_faster_whisper_is_preserved_even_with_gemini_key(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "pc-gemini-key")

        local_backend = MagicMock()
        local_backend.backend_id = "faster-whisper"
        local_backend.supports_hotwords = True
        local_backend.health.return_value = True
        local_backend.transcribe.return_value = TranscriptionResult(
            text="Yerel whisper sonucu",
            language="tr",
            confidence=0.98,
            duration_seconds=1.2,
        )

        client = TestClient(_speech_app(local_backend))

        health_resp = client.get("/v1/speech/health")
        assert health_resp.status_code == 200
        assert health_resp.json() == {"available": True, "backend": "faster-whisper"}

        transcribe_resp = client.post(
            "/v1/speech/transcribe",
            files={"file": ("ses.wav", b"wav-bytes", "audio/wav")},
        )
        assert transcribe_resp.status_code == 200
        assert transcribe_resp.json()["text"] == "Yerel whisper sonucu"
        local_backend.transcribe.assert_called_once()

    def test_unhealthy_local_backend_falls_back_to_gemini(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fallback-key")

        broken_local = MagicMock()
        broken_local.backend_id = "faster-whisper"
        broken_local.health.return_value = False
        broken_local.last_error.return_value = "faster-whisper yüklü değil"

        def fake_post(self, model_name, api_key, payload):
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": "Yedek transkript"}]}}]},
            )

        monkeypatch.setattr(
            "openjarvis.server.gemini_stt.GeminiSpeechBackend._post_generate_content",
            fake_post,
        )

        client = TestClient(_speech_app(broken_local))

        health_resp = client.get("/v1/speech/health")
        assert health_resp.status_code == 200
        assert health_resp.json() == {"available": True, "backend": "gemini-cloud"}

        transcribe_resp = client.post(
            "/v1/speech/transcribe",
            files={"file": ("blob", b"ogg-bytes", "audio/ogg")},
        )
        assert transcribe_resp.status_code == 200
        assert transcribe_resp.json()["text"] == "Yedek transkript"
        broken_local.transcribe.assert_not_called()


class TestV1ModelsGeminiPriority:
    def test_multi_engine_with_nim_puts_gemini_before_bigcode_starcoder(self, monkeypatch):
        monkeypatch.delenv("MAMED_STANDARD_MODEL", raising=False)
        monkeypatch.delenv("MAMED_FAST_MODEL", raising=False)
        monkeypatch.setenv("GEMINI_API_KEY", "test-key")

        nim = _make_mock_engine(
            ["bigcode/starcoder2-15b", "meta/llama-3.1-70b-instruct"],
            engine_id="nim",
            is_cloud=False,
        )
        cloud = _make_mock_engine(
            ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gpt-4o"],
            engine_id="cloud",
            is_cloud=True,
        )
        multi = MultiEngine([("nim", nim), ("cloud", cloud)])

        app = create_app(
            multi,
            "gemini-3.5-flash",
            engine_name="multi",
            config=_test_config(),
        )
        resp = TestClient(app).get("/v1/models")

        assert resp.status_code == 200
        items = resp.json()["data"]
        ids = [m["id"] for m in items]
        assert ids[0] == "gemini-3.5-flash"
        assert ids[1] == "gemini-3.5-flash-lite"
        assert "bigcode/starcoder2-15b" in ids
        assert ids.index("bigcode/starcoder2-15b") > 1
        assert items[0]["owned_by"] in ("google", "mamed")
        assert items[1]["owned_by"] in ("google", "mamed")
        assert items[ids.index("bigcode/starcoder2-15b")]["owned_by"] == "nim"

    def test_nim_first_entry_never_beats_mamed_gemini_even_without_cloud_engine(self, monkeypatch):
        monkeypatch.delenv("MAMED_STANDARD_MODEL", raising=False)
        monkeypatch.delenv("MAMED_FAST_MODEL", raising=False)
        monkeypatch.setenv("GEMINI_API_KEY", "test-key")

        nim = _make_mock_engine(
            ["bigcode/starcoder2-15b", "nvidia/nemotron-4-340b-instruct"],
            engine_id="nim",
        )
        app = create_app(
            nim,
            "bigcode/starcoder2-15b",
            engine_name="nim",
            config=_test_config(),
        )
        resp = TestClient(app).get("/v1/models")

        assert resp.status_code == 200
        ids = [m["id"] for m in resp.json()["data"]]
        assert ids[:2] == ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
        assert ids[2] == "bigcode/starcoder2-15b"

    def test_respects_custom_active_and_mamed_env_models(self, monkeypatch):
        monkeypatch.setenv("MAMED_STANDARD_MODEL", "gemini-3.5-flash")
        monkeypatch.setenv("MAMED_FAST_MODEL", "gemini-3.5-flash-lite")

        nim = _make_mock_engine(["bigcode/starcoder2-15b"], engine_id="nim")
        app = create_app(
            nim,
            "gemini-2.5-flash",
            engine_name="nim",
            config=_test_config(),
        )
        resp = TestClient(app).get("/v1/models")

        assert resp.status_code == 200
        items = resp.json()["data"]
        assert [m["id"] for m in items] == [
            "gemini-2.5-flash",
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
            "bigcode/starcoder2-15b",
        ]
        assert items[0]["owned_by"] in ("google", "mamed")

    def test_cloud_only_oracle_vm_lists_gemini_without_calling_ollama(self, monkeypatch):
        monkeypatch.delenv("MAMED_STANDARD_MODEL", raising=False)
        monkeypatch.delenv("MAMED_FAST_MODEL", raising=False)
        monkeypatch.setenv("GEMINI_API_KEY", "oracle-key")

        cloud = _make_mock_engine(
            ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gpt-4o"],
            engine_id="cloud",
            is_cloud=True,
        )
        app = create_app(
            cloud,
            "gemini-3.5-flash",
            engine_name="cloud",
            config=_test_config(),
        )

        with patch(
            "openjarvis.server.cloud_router.list_local_models",
            new_callable=AsyncMock,
            return_value=[],
        ) as mock_local:
            resp = TestClient(app).get("/v1/models")

        assert resp.status_code == 200
        ids = [m["id"] for m in resp.json()["data"]]
        assert ids == ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
        mock_local.assert_not_called()

    def test_non_gemini_local_engine_remains_unchanged(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        monkeypatch.delenv("MAMED_STANDARD_MODEL", raising=False)
        monkeypatch.delenv("MAMED_FAST_MODEL", raising=False)

        local = _make_mock_engine(["qwen3.5:4b", "llama3:8b"], engine_id="ollama")
        app = create_app(local, "qwen3.5:4b", engine_name="ollama", config=_test_config())
        resp = TestClient(app).get("/v1/models")

        assert resp.status_code == 200
        assert [m["id"] for m in resp.json()["data"]] == ["qwen3.5:4b", "llama3:8b"]
