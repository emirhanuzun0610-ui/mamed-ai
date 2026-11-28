import { useState, useCallback, useRef, useEffect } from 'react';
import { transcribeAudio, fetchSpeechHealth } from '../lib/api';

export type SpeechState = 'idle' | 'recording' | 'transcribing';

export interface WakeSpeechAlternative {
  transcript?: string;
  confidence?: number;
}

export interface WakeSpeechResultItem {
  isFinal?: boolean;
  [index: number]: WakeSpeechAlternative | undefined;
  length?: number;
}

export interface WakeSpeechEvent {
  resultIndex?: number;
  results: ArrayLike<WakeSpeechResultItem>;
}

interface SpeechRecognitionErrorEvent {
  error: string;
  message?: string;
}

interface SpeechRecognitionInstance {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((event: WakeSpeechEvent) => void) | null;
  onerror: ((event: SpeechRecognitionErrorEvent) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort?: () => void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionInstance;

function getSpeechRecognitionCtor(): SpeechRecognitionCtor | null {
  if (typeof window === 'undefined') return null;
  const w = window as unknown as {
    SpeechRecognition?: SpeechRecognitionCtor;
    webkitSpeechRecognition?: SpeechRecognitionCtor;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export function isWakeWordSupported(): boolean {
  return Boolean(getSpeechRecognitionCtor());
}

function hasMediaRecorderSupport(): boolean {
  return (
    typeof navigator !== 'undefined' &&
    Boolean(navigator.mediaDevices?.getUserMedia) &&
    typeof MediaRecorder !== 'undefined'
  );
}

export function filenameFromMimeType(mimeType?: string): string {
  const mime = (mimeType || '').toLowerCase();
  if (mime.includes('mp4') || mime.includes('m4a') || mime.includes('aac')) {
    return 'recording.m4a';
  }
  if (mime.includes('ogg')) {
    return 'recording.ogg';
  }
  if (mime.includes('wav')) {
    return 'recording.wav';
  }
  if (mime.includes('mpeg') || mime.includes('mp3')) {
    return 'recording.mp3';
  }
  return 'recording.webm';
}

export function pickAudioRecordingConfig(): { mimeType?: string; filename: string } {
  const candidates: Array<{ mimeType: string; filename: string }> = [
    { mimeType: 'audio/webm;codecs=opus', filename: 'recording.webm' },
    { mimeType: 'audio/webm', filename: 'recording.webm' },
    { mimeType: 'audio/ogg;codecs=opus', filename: 'recording.ogg' },
    { mimeType: 'audio/ogg', filename: 'recording.ogg' },
    { mimeType: 'audio/mp4', filename: 'recording.m4a' },
  ];
  if (
    typeof MediaRecorder !== 'undefined' &&
    typeof MediaRecorder.isTypeSupported === 'function'
  ) {
    for (const candidate of candidates) {
      try {
        if (MediaRecorder.isTypeSupported(candidate.mimeType)) {
          return candidate;
        }
      } catch {
        // Desteklenmeyen mimeType denemesini yoksay
      }
    }
  }
  return { filename: 'recording.webm' };
}

const WAKE_WORD_REGEX = /(?:mamed\s+uyan|mamed|memed\s+uyan|memed)[,.:!\s]*(.*)/i;

export function matchWakeWordCommand(transcript: string): string | null {
  const cleaned = transcript.trim();
  if (!cleaned) return null;
  const match = cleaned.match(WAKE_WORD_REGEX);
  if (!match) return null;
  const after = (match[1] ?? '').trim();
  return after || 'Merhaba Mamed, buradayım.';
}

export function extractWakeWordCommands(
  event: WakeSpeechEvent,
  lastProcessedIndex: number,
): { commands: string[]; nextProcessedIndex: number } {
  const results = event?.results;
  if (!results || results.length === 0) {
    return { commands: [], nextProcessedIndex: lastProcessedIndex };
  }
  const eventStart =
    typeof event.resultIndex === 'number' && event.resultIndex >= 0
      ? event.resultIndex
      : 0;
  const startIdx = Math.max(eventStart, lastProcessedIndex + 1);
  const commands: string[] = [];
  let nextIdx = lastProcessedIndex;

  for (let i = startIdx; i < results.length; i++) {
    const item = results[i];
    if (!item || item.isFinal === false) continue;
    nextIdx = i;
    const transcript = item[0]?.transcript ?? '';
    const cmd = matchWakeWordCommand(transcript);
    if (cmd) {
      commands.push(cmd);
    }
  }

  return { commands, nextProcessedIndex: nextIdx };
}

function mapMediaErrorMessage(err: unknown): string {
  const name = err instanceof Error ? err.name : '';
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError' || name === 'SecurityError') {
    return 'Mikrofon izni reddedildi';
  }
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
    return 'Mikrofon cihazı bulunamadı';
  }
  if (name === 'NotReadableError' || name === 'TrackStartError') {
    return 'Mikrofon başka bir uygulama tarafından kullanılıyor';
  }
  return 'Mikrofon başlatılamadı';
}

export type SpeechTransport = 'server' | 'browser' | 'none';

export function resolveSpeechTransport({
  serverAvailable,
  hasMediaRecorder,
  hasBrowserStt,
}: {
  serverAvailable: boolean;
  hasMediaRecorder: boolean;
  hasBrowserStt: boolean;
}): SpeechTransport {
  if (serverAvailable && hasMediaRecorder) return 'server';
  if (hasBrowserStt) return 'browser';
  return 'none';
}

export function mapSpeechRecognitionError(code: string): { message: string | null; fatal: boolean } {
  switch (code) {
    case 'not-allowed':
    case 'service-not-allowed':
      return {
        message: 'Mikrofon izni reddedildi. Tarayıcı ayarlarından mikrofon izni verin.',
        fatal: true,
      };
    case 'audio-capture':
      return {
        message: 'Mikrofon cihazı bulunamadı veya erişilemiyor.',
        fatal: true,
      };
    case 'language-not-supported':
      return {
        message: 'Tarayıcı Türkçe sesli uyandırmayı desteklemiyor.',
        fatal: true,
      };
    case 'no-speech':
    case 'aborted':
      return { message: null, fatal: false };
    case 'network':
      return {
        message: 'Tarayıcı ses tanıma servisine ulaşılamadı.',
        fatal: false,
      };
    default:
      return {
        message: 'Sesli uyandırma beklenmedik şekilde durdu.',
        fatal: false,
      };
  }
}

// Mikrofonla manuel kayıt yapılırken wake-word dinleyicisinin mikrofonu tutmasını önleyen
// senkron koordinasyon katmanı.
const activeRecordingInstances = new Set<symbol>();
const wakePauseListeners = new Set<(paused: boolean) => void>();

function setManualRecordingActive(instanceId: symbol, active: boolean): void {
  const wasPaused = activeRecordingInstances.size > 0;
  if (active) {
    activeRecordingInstances.add(instanceId);
  } else {
    activeRecordingInstances.delete(instanceId);
  }
  const isPaused = activeRecordingInstances.size > 0;
  if (wasPaused !== isPaused) {
    for (const listener of wakePauseListeners) {
      listener(isPaused);
    }
  }
}

export function useSpeech() {
  const [state, setState] = useState<SpeechState>('idle');
  const [error, setError] = useState<string | null>(null);
  const [available, setAvailable] = useState(Boolean(getSpeechRecognitionCtor()));
  const stateRef = useRef<SpeechState>('idle');
  const instanceIdRef = useRef<symbol>(Symbol('useSpeech'));
  const serverAvailableRef = useRef<boolean | null>(null);
  const healthPromiseRef = useRef<Promise<boolean> | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const selectedMimeRef = useRef<string | undefined>(undefined);
  const chunksRef = useRef<Blob[]>([]);
  const streamRef = useRef<MediaStream | null>(null);
  const recognitionRef = useRef<SpeechRecognitionInstance | null>(null);
  const transcriptRef = useRef<string>('');
  const resolveBrowserRef = useRef<((text: string) => void) | null>(null);

  const updateState = useCallback((next: SpeechState) => {
    stateRef.current = next;
    setState(next);
  }, []);

  const stopStreamTracks = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
  }, []);

  useEffect(() => {
    let cancelled = false;
    const hasBrowserStt = Boolean(getSpeechRecognitionCtor());
    const probe = fetchSpeechHealth()
      .then((health) => {
        const serverOk = Boolean(health?.available);
        serverAvailableRef.current = serverOk;
        if (!cancelled) {
          setAvailable(
            resolveSpeechTransport({
              serverAvailable: serverOk,
              hasMediaRecorder: hasMediaRecorderSupport(),
              hasBrowserStt,
            }) !== 'none',
          );
        }
        return serverOk;
      })
      .catch(() => {
        serverAvailableRef.current = false;
        if (!cancelled) {
          setAvailable(
            resolveSpeechTransport({
              serverAvailable: false,
              hasMediaRecorder: hasMediaRecorderSupport(),
              hasBrowserStt,
            }) !== 'none',
          );
        }
        return false;
      });
    healthPromiseRef.current = probe;

    const instanceId = instanceIdRef.current;
    return () => {
      cancelled = true;
      setManualRecordingActive(instanceId, false);
      try {
        recognitionRef.current?.abort?.();
      } catch {
        try {
          recognitionRef.current?.stop();
        } catch {}
      }
      recognitionRef.current = null;
      if (mediaRecorderRef.current && mediaRecorderRef.current.state === 'recording') {
        try {
          mediaRecorderRef.current.stop();
        } catch {}
      }
      mediaRecorderRef.current = null;
      streamRef.current?.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    };
  }, []);

  const startRecording = useCallback(async (): Promise<void> => {
    if (stateRef.current !== 'idle') return;

    setError(null);
    transcriptRef.current = '';
    setManualRecordingActive(instanceIdRef.current, true);

    let serverStt = serverAvailableRef.current;
    if (serverStt === null && healthPromiseRef.current) {
      serverStt = await healthPromiseRef.current;
    }

    const transport = resolveSpeechTransport({
      serverAvailable: Boolean(serverStt),
      hasMediaRecorder: hasMediaRecorderSupport(),
      hasBrowserStt: Boolean(getSpeechRecognitionCtor()),
    });

    // 1. Öncelik: Sunucu STT (/v1/speech/health available: true) + MediaRecorder -> /v1/speech/transcribe
    // Chrome/Edge dışındaki tarayıcılarda (Firefox, Safari, PWA) da güvenilir biçimde çalışır.
    if (transport === 'server') {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        streamRef.current = stream;

        const { mimeType } = pickAudioRecordingConfig();
        let recorder: MediaRecorder;
        try {
          recorder = mimeType
            ? new MediaRecorder(stream, { mimeType })
            : new MediaRecorder(stream);
        } catch {
          recorder = new MediaRecorder(stream);
        }
        selectedMimeRef.current = recorder.mimeType || mimeType;
        chunksRef.current = [];

        recorder.ondataavailable = (e) => {
          if (e.data && e.data.size > 0) {
            chunksRef.current.push(e.data);
          }
        };
        recorder.onerror = () => {
          mediaRecorderRef.current = null;
          chunksRef.current = [];
          stopStreamTracks();
          setManualRecordingActive(instanceIdRef.current, false);
          updateState('idle');
          setError('Ses kaydı sırasında hata oluştu');
        };

        recorder.start();
        mediaRecorderRef.current = recorder;
        updateState('recording');
        return;
      } catch (err) {
        stopStreamTracks();
        setManualRecordingActive(instanceIdRef.current, false);
        updateState('idle');
        setError(mapMediaErrorMessage(err));
        return;
      }
    }

    // 2. Fallback: Sunucu STT yoksa tarayıcı SpeechRecognition (tr-TR) kullan
    const SR = transport === 'browser' ? getSpeechRecognitionCtor() : null;
    if (SR) {
      try {
        const rec = new SR();
        rec.lang = 'tr-TR';
        rec.continuous = true;
        rec.interimResults = false;
        rec.maxAlternatives = 1;
        rec.onresult = (ev) => {
          const parts: string[] = [];
          for (let i = 0; i < ev.results.length; i++) {
            const item = ev.results[i];
            if (!item || item.isFinal === false) continue;
            const text = item[0]?.transcript?.trim();
            if (text) parts.push(text);
          }
          transcriptRef.current = parts.join(' ').trim();
        };
        rec.onerror = (ev) => {
          const mapped = mapSpeechRecognitionError(ev.error);
          if (mapped.message) {
            setError(mapped.message);
          }
          recognitionRef.current = null;
          setManualRecordingActive(instanceIdRef.current, false);
          updateState('idle');
          if (resolveBrowserRef.current) {
            const cb = resolveBrowserRef.current;
            resolveBrowserRef.current = null;
            cb(transcriptRef.current);
          }
        };
        rec.onend = () => {
          recognitionRef.current = null;
          setManualRecordingActive(instanceIdRef.current, false);
          updateState('idle');
          if (resolveBrowserRef.current) {
            const cb = resolveBrowserRef.current;
            resolveBrowserRef.current = null;
            cb(transcriptRef.current);
          }
        };
        recognitionRef.current = rec;
        rec.start();
        updateState('recording');
        return;
      } catch (err) {
        recognitionRef.current = null;
        setManualRecordingActive(instanceIdRef.current, false);
        updateState('idle');
        setError(mapMediaErrorMessage(err));
        return;
      }
    }

    setManualRecordingActive(instanceIdRef.current, false);
    updateState('idle');
    setError(
      hasMediaRecorderSupport()
        ? 'Ses tanıma motoru hazır değil'
        : 'Bu tarayıcı mikrofonla ses kaydını desteklemiyor',
    );
  }, [stopStreamTracks, updateState]);

  const stopRecording = useCallback(async (): Promise<string> => {
    if (recognitionRef.current) {
      const rec = recognitionRef.current;
      recognitionRef.current = null;
      return new Promise((resolve) => {
        resolveBrowserRef.current = resolve;
        updateState('transcribing');
        try {
          rec.stop();
        } catch {
          resolveBrowserRef.current = null;
          setManualRecordingActive(instanceIdRef.current, false);
          updateState('idle');
          resolve(transcriptRef.current);
          return;
        }
        window.setTimeout(() => {
          if (resolveBrowserRef.current) {
            const cb = resolveBrowserRef.current;
            resolveBrowserRef.current = null;
            setManualRecordingActive(instanceIdRef.current, false);
            updateState('idle');
            cb(transcriptRef.current);
          }
        }, 1200);
      });
    }

    return new Promise((resolve, reject) => {
      const recorder = mediaRecorderRef.current;
      if (!recorder || recorder.state !== 'recording') {
        mediaRecorderRef.current = null;
        stopStreamTracks();
        setManualRecordingActive(instanceIdRef.current, false);
        updateState('idle');
        reject(new Error('Kayıt aktif değil'));
        return;
      }

      recorder.onstop = async () => {
        mediaRecorderRef.current = null;
        stopStreamTracks();
        setManualRecordingActive(instanceIdRef.current, false);

        const mime = recorder.mimeType || selectedMimeRef.current || 'audio/webm';
        const filename = filenameFromMimeType(mime);
        const blob = new Blob(chunksRef.current, { type: mime });
        chunksRef.current = [];

        if (blob.size === 0) {
          updateState('idle');
          setError('Ses kaydı alınamadı, lütfen tekrar dene');
          resolve('');
          return;
        }

        updateState('transcribing');
        try {
          const result = await transcribeAudio(blob, filename, {
            language: 'tr',
            hotwords: 'Mamed, Mamed uyan',
          });
          updateState('idle');
          resolve(result.text);
        } catch (err) {
          updateState('idle');
          const msg = err instanceof Error ? err.message : 'Ses metne çevrilemedi';
          setError(msg);
          reject(err);
        }
      };

      recorder.stop();
    });
  }, [stopStreamTracks, updateState]);

  return {
    state,
    error,
    available,
    startRecording,
    stopRecording,
    isRecording: state === 'recording',
    isTranscribing: state === 'transcribing',
  };
}

export interface UseWakeWordOptions {
  paused?: boolean;
}

export interface UseWakeWordResult {
  listening: boolean;
  supported: boolean;
  error: string | null;
}

/**
 * Türkçe uyandırma kelimesi ("Mamed" / "Mamed uyan") dinleyicisi.
 * Destekleyen tarayıcılarda yerel SpeechRecognition ile çalışır; mikrofon kaydı
 * sırasında otomatik duraklatılır ve kalıcı hatalarda yeniden başlatma döngüsüne girmez.
 */
export function useWakeWord(
  enabled: boolean,
  onCommand: (commandText: string) => void,
  options?: UseWakeWordOptions,
): UseWakeWordResult {
  const supported = isWakeWordSupported();
  const [listening, setListening] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [manualPaused, setManualPaused] = useState(() => activeRecordingInstances.size > 0);
  const onCommandRef = useRef(onCommand);
  onCommandRef.current = onCommand;
  const activeStopRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    setManualPaused(activeRecordingInstances.size > 0);
    const listener = (paused: boolean) => {
      if (paused) {
        activeStopRef.current?.();
      }
      setManualPaused(paused);
    };
    wakePauseListeners.add(listener);
    return () => {
      wakePauseListeners.delete(listener);
    };
  }, []);

  const paused = Boolean(options?.paused) || manualPaused;

  useEffect(() => {
    if (!enabled) {
      setListening(false);
      setError(null);
      return;
    }

    const SR = getSpeechRecognitionCtor();
    if (!SR) {
      setListening(false);
      setError('Bu tarayıcı "Mamed Uyan" sesli uyandırmayı desteklemiyor (Chrome veya Edge kullanın).');
      return;
    }

    if (paused) {
      setListening(false);
      return;
    }

    setError(null);
    let stopped = false;
    let fatalError = false;
    let consecutiveErrors = 0;
    let restartTimer: number | null = null;
    let rec: SpeechRecognitionInstance | null = null;

    const clearRestartTimer = () => {
      if (restartTimer !== null) {
        window.clearTimeout(restartTimer);
        restartTimer = null;
      }
    };

    const stopNow = () => {
      stopped = true;
      clearRestartTimer();
      setListening(false);
      const current = rec;
      rec = null;
      if (current) {
        try {
          if (current.abort) {
            current.abort();
          } else {
            current.stop();
          }
        } catch {}
      }
    };
    activeStopRef.current = stopNow;

    const startLoop = () => {
      if (stopped || fatalError) return;
      let lastProcessedIndex = -1;
      try {
        const instance = new SR();
        rec = instance;
        instance.lang = 'tr-TR';
        instance.continuous = true;
        instance.interimResults = false;
        instance.maxAlternatives = 1;

        instance.onresult = (ev) => {
          if (stopped || fatalError) return;
          consecutiveErrors = 0;
          const { commands, nextProcessedIndex } = extractWakeWordCommands(
            ev,
            lastProcessedIndex,
          );
          lastProcessedIndex = nextProcessedIndex;
          for (const cmd of commands) {
            onCommandRef.current(cmd);
          }
        };

        instance.onerror = (ev) => {
          setListening(false);
          const code = ev?.error || '';
          const mapped = mapSpeechRecognitionError(code);
          if (mapped.fatal) {
            fatalError = true;
            stopped = true;
            clearRestartTimer();
            setError(mapped.message);
            try {
              if (instance.abort) instance.abort();
              else instance.stop();
            } catch {}
            return;
          }
          if (code !== 'no-speech' && code !== 'aborted') {
            consecutiveErrors += 1;
            const threshold = code === 'network' ? 2 : 3;
            if (consecutiveErrors >= threshold) {
              fatalError = true;
              stopped = true;
              clearRestartTimer();
              setError(mapped.message || 'Sesli uyandırma durduruldu.');
              try {
                if (instance.abort) instance.abort();
                else instance.stop();
              } catch {}
            }
          }
        };

        instance.onend = () => {
          setListening(false);
          if (!stopped && !fatalError) {
            clearRestartTimer();
            restartTimer = window.setTimeout(startLoop, 600);
          }
        };

        instance.start();
        setListening(true);
      } catch {
        fatalError = true;
        stopped = true;
        clearRestartTimer();
        setListening(false);
        setError('Sesli uyandırma başlatılamadı. Mikrofon iznini kontrol edin.');
      }
    };

    startLoop();
    return () => {
      if (activeStopRef.current === stopNow) {
        activeStopRef.current = null;
      }
      stopNow();
    };
  }, [enabled, paused]);

  return { listening, supported, error };
}
