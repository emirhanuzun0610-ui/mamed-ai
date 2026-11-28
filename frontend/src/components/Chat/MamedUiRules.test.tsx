import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

class MemoryStorage {
  private store = new Map<string, string>();
  getItem(key: string) {
    return this.store.get(key) ?? null;
  }
  setItem(key: string, value: string) {
    this.store.set(key, String(value));
  }
}

beforeEach(() => {
  vi.resetModules();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage = new MemoryStorage();
});

afterEach(() => {
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage = undefined;
  vi.unstubAllGlobals();
});

describe('Mamed UI rules & removals', () => {
  it('MicButton provides clear Turkish tooltips/labels in every state including active states', async () => {
    const { MicButton, getMicTooltipText } = await import('./MicButton');

    expect(getMicTooltipText('idle')).toBe('Sesli komut (Bas-Konuş)');
    expect(getMicTooltipText('recording')).toBe('Kaydı durdur');
    expect(getMicTooltipText('transcribing')).toBe('Metne çevriliyor...');
    expect(getMicTooltipText('idle', 'not-enabled')).toBe('Ayarlardan sesli girişi aç');
    expect(getMicTooltipText('idle', 'no-backend')).toBe('Ses motoru hazır değil');
    expect(getMicTooltipText('idle', 'streaming')).toBe('Yanıt bekleniyor');

    const activeIdleHtml = renderToStaticMarkup(<MicButton state="idle" onClick={() => {}} />);
    expect(activeIdleHtml).toContain('aria-label="Sesli komut (Bas-Konuş)"');

    const activeRecordingHtml = renderToStaticMarkup(<MicButton state="recording" onClick={() => {}} />);
    expect(activeRecordingHtml).toContain('aria-label="Kaydı durdur"');
    expect(activeRecordingHtml).toContain('aria-pressed="true"');
  });

  it('Sidebar keeps only Sohbet, Panel, Kayıtlar, Ayarlar and removes model selector & removed pages', async () => {
    const { Sidebar } = await import('../Sidebar/Sidebar');

    const html = renderToStaticMarkup(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar />
      </MemoryRouter>,
    );

    expect(html).toContain('Sohbet');
    expect(html).toContain('Panel');
    expect(html).toContain('Kayıtlar');
    expect(html).toContain('Ayarlar');

    expect(html).not.toContain('Başlangıç');
    expect(html).not.toContain('Veri Kaynakları');
    expect(html).not.toContain('Ajanlar');
    expect(html).not.toContain('⌘K');
    expect(html).not.toContain('bigcode/starcoder2-15b');
  });

  it('ModeBar preserves Hızlı, Dengeli, Derin, Oto, Mamed Uyan, Speaker and reserves space for ApprovalBell', async () => {
    const { ModeBar } = await import('./ModeBar');

    const html = renderToStaticMarkup(<ModeBar wakeListening={false} wakeSupported={true} />);

    expect(html).toContain('Hızlı');
    expect(html).toContain('Dengeli');
    expect(html).toContain('Derin');
    expect(html).toContain('Oto');
    expect(html).toContain('Mamed Uyan');
    expect(html).toContain('pr-14');
  });

  it('InputArea omits Deep Research toggle and corpus sync text', async () => {
    const { InputArea } = await import('./InputArea');

    const html = renderToStaticMarkup(<InputArea />);

    expect(html).not.toContain('Derin Araştırma');
    expect(html).not.toContain('senkronizasyon sürüyor');
    expect(html).toContain('Mesajı gönder');
  });

  it('ChatPage and ChatArea omit SystemPanel, panel toggle bar, and data-sources hints', async () => {
    const { ChatPage } = await import('../../pages/ChatPage');

    const html = renderToStaticMarkup(
      <MemoryRouter initialEntries={['/']}>
        <ChatPage />
      </MemoryRouter>,
    );

    expect(html).not.toContain('Sistem panelini');
    expect(html).not.toContain('Veri Kaynaklarını Bağla');
    expect(html).not.toContain('Mesajlaşma Kanallarını Kur');
    expect(html).not.toContain('Cost Comparison');
    expect(html).toContain('Ben Mamed');
  });
});
