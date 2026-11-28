import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ModelInfo } from '../types';

class MemoryStorage {
  private store = new Map<string, string>();

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.store.set(key, String(value));
  }
}

const model = (id: string, owned_by = 'openjarvis'): ModelInfo => ({
  id,
  object: 'model',
  created: 0,
  owned_by,
});

beforeEach(() => {
  vi.resetModules();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage =
    new MemoryStorage();
});

afterEach(() => {
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage =
    undefined;
});

describe('setModels', () => {
  it('defaults to gemini-3.5-flash and ignores embedding-only models', async () => {
    const { useAppStore } = await import('./store');

    useAppStore.getState().setModels([model('nomic-embed-text')]);

    expect(useAppStore.getState().selectedModel).toBe('gemini-3.5-flash');
  });

  it('never overwrites selectedModel with bigcode/starcoder2-15b', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('gemini-3.5-flash');

    useAppStore.getState().setModels([model('bigcode/starcoder2-15b', 'nim')]);

    expect(useAppStore.getState().selectedModel).toBe('gemini-3.5-flash');
  });

  it('restores active Mamed mode model when selectedModel was starcoder or empty', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.setState({
      mamedMode: 'fast',
      mamedModesMeta: {
        fast: {
          id: 'fast',
          label: 'Hızlı Mod',
          short_label: 'Hızlı',
          description: 'Hızlı mod',
          model: 'gemini-3.5-flash-lite',
          color: '#10b981',
        },
      },
      selectedModel: 'bigcode/starcoder2-15b',
    });

    useAppStore.getState().setModels([model('bigcode/starcoder2-15b', 'nim')]);

    expect(useAppStore.getState().selectedModel).toBe('gemini-3.5-flash-lite');
  });

  it('replaces an embedding selection with active Mamed mode model instead of starcoder', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('all-minilm:latest');

    useAppStore.getState().setModels([
      model('all-minilm:latest'),
      model('bigcode/starcoder2-15b', 'nim'),
    ]);

    expect(useAppStore.getState().selectedModel).toBe('gemini-3.5-flash');
  });
});
