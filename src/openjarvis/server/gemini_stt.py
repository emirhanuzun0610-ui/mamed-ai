"""Google Gemini tabanlı hafif bulut konuşma-metin (STT) motoru."""

from __future__ import annotations

import base64
import io
import logging
import math
import os
import wave
from typing import Any, List, Optional

import httpx

from openjarvis.speech._stubs import SpeechBackend, TranscriptionResult

logger = logging.getLogger(__name__)

DEFAULT_STT_MODEL = "gemini-2.5-flash"
FALLBACK_STT_MODEL = "gemini-3.5-flash"
_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

_FORMAT_TO_MIME: dict[str, str] = {
    "webm": "audio/webm",
    "wav": "audio/wav",
    "wave": "audio/wav",
    "ogg": "audio/ogg",
    "oga": "audio/ogg",
    "opus": "audio/ogg",
    "mp3": "audio/mp3",
    "mpeg": "audio/mp3",
    "mpga": "audio/mp3",
    "m4a": "audio/mp4",
    "mp4": "audio/mp4",
    "flac": "audio/flac",
    "aac": "audio/aac",
}


def resolve_audio_mime_type(audio_format: str) -> str:
    """Ses dosya uzantısını veya MIME türünü Gemini uyumlu MIME türüne çevirir."""
    raw = (audio_format or "wav").strip().lower()
    if ";" in raw:
        raw = raw.split(";", 1)[0].strip()
    if raw.startswith("audio/"):
        subtype = raw.split("/", 1)[1]
        return _FORMAT_TO_MIME.get(subtype, raw)
    ext = raw.lstrip(".")
    return _FORMAT_TO_MIME.get(ext, "audio/wav")


def _wav_duration_seconds(audio: bytes) -> float:
    """WAV baytlarından ek kütüphane olmadan ses süresini saniye cinsinden okur."""
    try:
        with wave.open(io.BytesIO(audio), "rb") as wav_file:
            rate = wav_file.getframerate()
            frames = wav_file.getnframes()
            if rate > 0 and frames >= 0:
                return round(frames / float(rate), 3)
    except Exception:
        pass
    return 0.0


def _build_transcription_prompt(language: str, hotwords: Optional[str]) -> str:
    """Ses transkripsiyonu için yalın talimat metnini oluşturur."""
    lang = (language or "tr").strip() or "tr"
    if lang.lower().startswith("tr"):
        prompt = (
            "Bu ses kaydını kelimesi kelimesine Türkçe (tr) olarak yazıya dök. "
            "Yalnızca konuşulan metni döndür; açıklama, yorum, başlık, zaman damgası "
            "veya markdown/tırnak ekleme. Konuşma yoksa boş yanıt ver."
        )
        if hotwords:
            prompt += f" Olası özel isimler ve anahtar kelimeler: {hotwords}."
        return prompt

    prompt = (
        f"Transcribe this audio verbatim in language '{lang}'. "
        "Return ONLY the spoken transcript text with no commentary, labels, "
        "timestamps, or markdown. If there is no speech, return an empty string."
    )
    if hotwords:
        prompt += f" Vocabulary hints: {hotwords}."
    return prompt


def _should_retry_model_fallback(response: httpx.Response) -> bool:
    """Model bulunamadı/desteklenmiyor yanıtlarında yedek modele geçiş yapılıp yapılmayacağını belirler."""
    if response.status_code == 404:
        return True
    if response.status_code != 400:
        return False
    lower = (response.text or "").lower()
    return "model" in lower and ("not found" in lower or "not supported" in lower or "invalid" in lower)


def _extract_error_detail(response: httpx.Response) -> str:
    """Gemini hata gövdesinden anahtar sızdırmadan okunabilir mesaj çıkarır."""
    try:
        payload = response.json()
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
    except Exception:
        pass
    text = (response.text or "").strip()
    return text[:300] if text else f"HTTP {response.status_code}"


def _extract_transcript_and_confidence(payload: dict[str, Any]) -> tuple[str, Optional[float]]:
    """Gemini generateContent yanıtından metni ve varsa güven skorunu çıkarır."""
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return "", None
    first = candidates[0] if isinstance(candidates[0], dict) else {}
    content = first.get("content")
    parts = content.get("parts") if isinstance(content, dict) else None
    text_chunks: list[str] = []
    if isinstance(parts, list):
        for part in parts:
            if isinstance(part, dict):
                chunk = part.get("text")
                if isinstance(chunk, str) and chunk:
                    text_chunks.append(chunk)
    text = "".join(text_chunks).strip()

    confidence: Optional[float] = None
    avg_logprobs = first.get("avgLogprobs")
    if isinstance(avg_logprobs, (int, float)) and not math.isnan(avg_logprobs):
        try:
            prob = math.exp(float(avg_logprobs))
            if 0.0 <= prob <= 1.0:
                confidence = round(prob, 4)
        except OverflowError:
            confidence = None
    return text, confidence


class GeminiSpeechBackend(SpeechBackend):
    """Yerel RAM tüketmeyen Google Gemini tabanlı bulut STT arka ucu."""

    backend_id = "gemini-cloud"
    supports_hotwords = True

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        model: Optional[str] = None,
        timeout: float = 60.0,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self._model = (model or "").strip() or None
        self._timeout = timeout
        self._http_client = http_client
        self._last_error: Optional[str] = None

    def _resolve_api_key(self) -> str:
        return self._api_key or os.environ.get("GEMINI_API_KEY", "").strip()

    def _candidate_models(self) -> List[str]:
        configured = (
            self._model
            or os.environ.get("MAMED_STT_MODEL", "").strip()
            or DEFAULT_STT_MODEL
        )
        ordered: List[str] = []
        for candidate in (configured, DEFAULT_STT_MODEL, FALLBACK_STT_MODEL):
            if candidate and candidate not in ordered:
                ordered.append(candidate)
        return ordered

    def _post_generate_content(
        self,
        model_name: str,
        api_key: str,
        payload: dict[str, Any],
    ) -> httpx.Response:
        url = f"{_GEMINI_API_BASE}/{model_name}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        if self._http_client is not None:
            return self._http_client.post(url, json=payload, headers=headers)
        with httpx.Client(timeout=self._timeout) as client:
            return client.post(url, json=payload, headers=headers)

    def transcribe(
        self,
        audio: bytes,
        *,
        format: str = "wav",
        language: Optional[str] = "tr",
        hotwords: Optional[str] = None,
    ) -> TranscriptionResult:
        """Ses baytlarını Gemini generateContent API ile metne çevirir."""
        api_key = self._resolve_api_key()
        if not api_key:
            self._last_error = "GEMINI_API_KEY ayarlı değil"
            raise RuntimeError(self._last_error)

        lang = (language or "tr").strip() or "tr"
        if not audio:
            self._last_error = None
            return TranscriptionResult(
                text="",
                language=lang,
                confidence=None,
                duration_seconds=0.0,
                segments=[],
            )

        mime_type = resolve_audio_mime_type(format)
        duration_seconds = _wav_duration_seconds(audio) if mime_type == "audio/wav" else 0.0
        prompt = _build_transcription_prompt(lang, hotwords)
        encoded_audio = base64.b64encode(audio).decode("ascii")

        payload: dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {
                            "inlineData": {
                                "mimeType": mime_type,
                                "data": encoded_audio,
                            }
                        },
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
                "maxOutputTokens": 2048,
            },
        }

        candidates = self._candidate_models()
        last_exc: Optional[Exception] = None
        for idx, model_name in enumerate(candidates):
            has_next = idx < len(candidates) - 1
            try:
                response = self._post_generate_content(model_name, api_key, payload)
            except httpx.HTTPError as exc:
                self._last_error = f"Gemini STT bağlantı hatası ({model_name}): {exc}"
                raise RuntimeError(self._last_error) from exc

            if response.is_success:
                data = response.json()
                text, confidence = _extract_transcript_and_confidence(data)
                self._last_error = None
                return TranscriptionResult(
                    text=text,
                    language=lang,
                    confidence=confidence,
                    duration_seconds=duration_seconds,
                    segments=[],
                )

            detail = _extract_error_detail(response)
            last_exc = RuntimeError(
                f"Gemini STT hatası ({model_name}, HTTP {response.status_code}): {detail}"
            )
            if has_next and _should_retry_model_fallback(response):
                logger.warning(
                    "Gemini STT modeli (%s) yanıt vermedi (%s); yedek modele geçiliyor.",
                    model_name,
                    response.status_code,
                )
                continue
            self._last_error = str(last_exc)
            raise last_exc

        self._last_error = str(last_exc) if last_exc else "Gemini STT başarısız oldu"
        raise RuntimeError(self._last_error)

    def health(self) -> bool:
        """GEMINI_API_KEY tanımlıysa bulut STT arka ucunu hazır olarak bildirir."""
        if self._resolve_api_key():
            self._last_error = None
            return True
        self._last_error = "GEMINI_API_KEY ayarlı değil"
        return False

    def last_error(self) -> Optional[str]:
        """Son hata mesajını döndürür."""
        return self._last_error

    def supported_formats(self) -> List[str]:
        """Desteklenen ses biçimlerini döndürür."""
        return ["webm", "wav", "ogg", "mp3", "m4a", "flac", "aac", "opus"]


__all__ = [
    "DEFAULT_STT_MODEL",
    "FALLBACK_STT_MODEL",
    "GeminiSpeechBackend",
    "resolve_audio_mime_type",
]
