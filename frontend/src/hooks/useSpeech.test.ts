import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  extractWakeWordCommands,
  filenameFromMimeType,
  isWakeWordSupported,
  mapSpeechRecognitionError,
  matchWakeWordCommand,
  resolveSpeechTransport,
} from './useSpeech';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('resolveSpeechTransport', () => {
  it('prefers server MediaRecorder STT when server STT and MediaRecorder are available', () => {
    expect(
      resolveSpeechTransport({
        serverAvailable: true,
        hasMediaRecorder: true,
        hasBrowserStt: true,
      }),
    ).toBe('server');

    expect(
      resolveSpeechTransport({
        serverAvailable: true,
        hasMediaRecorder: true,
        hasBrowserStt: false,
      }),
    ).toBe('server');
  });

  it('falls back to browser SpeechRecognition when server STT is unavailable', () => {
    expect(
      resolveSpeechTransport({
        serverAvailable: false,
        hasMediaRecorder: true,
        hasBrowserStt: true,
      }),
    ).toBe('browser');
  });

  it('returns none when neither server STT nor browser SpeechRecognition can run', () => {
    expect(
      resolveSpeechTransport({
        serverAvailable: false,
        hasMediaRecorder: true,
        hasBrowserStt: false,
      }),
    ).toBe('none');
  });
});

describe('filenameFromMimeType', () => {
  it('maps webm, ogg, and mp4 mime types to matching audio extensions', () => {
    expect(filenameFromMimeType('audio/webm;codecs=opus')).toBe('recording.webm');
    expect(filenameFromMimeType('audio/ogg;codecs=opus')).toBe('recording.ogg');
    expect(filenameFromMimeType('audio/mp4')).toBe('recording.m4a');
    expect(filenameFromMimeType(undefined)).toBe('recording.webm');
  });
});

describe('wake word matching and resultIndex deduplication', () => {
  it('extracts Turkish wake commands and default greeting', () => {
    expect(matchWakeWordCommand('Mamed uyan saat kaç?')).toBe('saat kaç?');
    expect(matchWakeWordCommand('Mamed')).toBe('Merhaba Mamed, buradayım.');
    expect(matchWakeWordCommand('Memed uyan')).toBe('Merhaba Mamed, buradayım.');
    expect(matchWakeWordCommand('Bugün hava çok güzel')).toBeNull();
  });

  it('uses resultIndex and lastProcessedIndex to avoid sending duplicate commands', () => {
    const firstEvent = {
      resultIndex: 0,
      results: [{ isFinal: true, 0: { transcript: 'Mamed yemekhane menüsü ne' } }],
    };
    const first = extractWakeWordCommands(firstEvent, -1);
    expect(first.commands).toEqual(['yemekhane menüsü ne']);
    expect(first.nextProcessedIndex).toBe(0);

    // Same resultIndex re-emitted in continuous mode must not fire again
    const duplicate = extractWakeWordCommands(firstEvent, first.nextProcessedIndex);
    expect(duplicate.commands).toEqual([]);
    expect(duplicate.nextProcessedIndex).toBe(0);

    // Subsequent results starting at resultIndex 1 are processed once
    const secondEvent = {
      resultIndex: 1,
      results: [
        { isFinal: true, 0: { transcript: 'Mamed yemekhane menüsü ne' } },
        { isFinal: true, 0: { transcript: 'Mamed uyan ders programı' } },
      ],
    };
    const second = extractWakeWordCommands(secondEvent, duplicate.nextProcessedIndex);
    expect(second.commands).toEqual(['ders programı']);
    expect(second.nextProcessedIndex).toBe(1);
  });

  it('skips interim results until finalized', () => {
    const interim = extractWakeWordCommands(
      {
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'Mamed yarın' } }],
      },
      -1,
    );
    expect(interim.commands).toEqual([]);
    expect(interim.nextProcessedIndex).toBe(-1);
  });
});

describe('wake word support and error handling', () => {
  it('detects unsupported browsers without SpeechRecognition', () => {
    vi.stubGlobal('window', {});
    expect(isWakeWordSupported()).toBe(false);
  });

  it('detects supported browsers with webkitSpeechRecognition', () => {
    vi.stubGlobal('window', { webkitSpeechRecognition: class {} });
    expect(isWakeWordSupported()).toBe(true);
  });

  it('marks permission and hardware errors as fatal with Turkish messages', () => {
    const denied = mapSpeechRecognitionError('not-allowed');
    expect(denied.fatal).toBe(true);
    expect(denied.message).toContain('Mikrofon izni reddedildi');

    const serviceDenied = mapSpeechRecognitionError('service-not-allowed');
    expect(serviceDenied.fatal).toBe(true);

    const noSpeech = mapSpeechRecognitionError('no-speech');
    expect(noSpeech.fatal).toBe(false);
    expect(noSpeech.message).toBeNull();
  });
});
