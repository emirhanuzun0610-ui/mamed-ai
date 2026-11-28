import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('../lib/api', () => ({
  fetchPendingApprovals: vi.fn(async () => []),
  approveAction: vi.fn(),
  denyAction: vi.fn(),
}));

import { ApprovalBell, TIER_STYLES, timeAgo } from './ApprovalBell';

describe('ApprovalBell Turkish localization & alignment', () => {
  it('renders at fixed top-2 right-3 z-40 with Turkish aria-label and title', () => {
    const html = renderToStaticMarkup(<ApprovalBell />);

    expect(html).toContain('fixed top-2 right-3 z-40');
    expect(html).toContain('aria-label="Ajan onayları"');
    expect(html).toContain('title="Ajan onayları"');
  });

  it('maps all approval tiers to Turkish labels', () => {
    expect(TIER_STYLES.trivial.label).toBe('Önemsiz');
    expect(TIER_STYLES.low.label).toBe('Düşük');
    expect(TIER_STYLES.medium.label).toBe('Orta');
    expect(TIER_STYLES.high.label).toBe('Yüksek');
  });

  it('formats relative timestamps in Turkish', () => {
    const now = Date.now();
    expect(timeAgo(new Date(now - 10_000).toISOString())).toBe('az önce');
    expect(timeAgo(new Date(now - 5 * 60_000).toISOString())).toBe('5 dk önce');
    expect(timeAgo(new Date(now - 3 * 3600_000).toISOString())).toBe('3 sa önce');
    expect(timeAgo(new Date(now - 2 * 86400_000).toISOString())).toBe('2 gün önce');
  });
});
