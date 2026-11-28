import { useCallback, useEffect, useState } from 'react';
import { Mail, RefreshCw, Plus, X, ShieldCheck, Ban } from 'lucide-react';
import {
  fetchSchoolMailRules,
  fetchSchoolMailStatus,
  triggerSchoolMailCheck,
  updateSchoolMailRules,
} from '../../lib/api';
import type { SchoolMailRules, SchoolMailStatus } from '../../lib/api';

const CONN_LABELS: Record<string, string> = {
  imap_idle: 'IMAP IDLE (Anlık)',
  imap_poll_15s: 'IMAP 15sn Kontrol',
  bagli_degil: 'Bağlı Değil',
};

export function SchoolMailCard() {
  const [status, setStatus] = useState<SchoolMailStatus | null>(null);
  const [rules, setRules] = useState<SchoolMailRules | null>(null);
  const [loading, setLoading] = useState(true);
  const [checking, setChecking] = useState(false);
  const [feedback, setFeedback] = useState<string>('');
  const [error, setError] = useState<string>('');
  const [newWhite, setNewWhite] = useState('');
  const [newBlack, setNewBlack] = useState('');

  const loadAll = useCallback(async () => {
    try {
      const [st, rl] = await Promise.all([fetchSchoolMailStatus(), fetchSchoolMailRules()]);
      setStatus(st);
      setRules(rl);
      setError('');
    } catch (e: any) {
      setError(e?.message || 'Okul e-posta verileri yüklenemedi.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCheckNow = async () => {
    setChecking(true);
    setFeedback('');
    setError('');
    try {
      const res = await triggerSchoolMailCheck();
      const checked = Number(res.checked_count || 0);
      const prof = Number(res.professor_count || 0);
      setFeedback(
        checked === 0
          ? 'Yeni e-posta bulunmuyor.'
          : `${checked} e-posta kontrol edildi (${prof} hoca maili).`,
      );
      await loadAll();
    } catch (e: any) {
      setError(e?.message || 'Anlık kontrol başarısız.');
    } finally {
      setChecking(false);
    }
  };

  const handleAddRule = async (field: 'professor_whitelist' | 'announcement_blacklist', raw: string) => {
    const val = raw.trim().toLowerCase();
    if (!val || !rules) return;
    const currentList = rules[field] || [];
    if (currentList.includes(val)) return;
    try {
      const updated = await updateSchoolMailRules({ [field]: [...currentList, val] });
      setRules(updated);
      if (field === 'professor_whitelist') setNewWhite('');
      else setNewBlack('');
    } catch (e: any) {
      setError(e?.message || 'Kural kaydedilemedi.');
    }
  };

  const handleRemoveRule = async (field: 'professor_whitelist' | 'announcement_blacklist', item: string) => {
    if (!rules) return;
    try {
      const updated = await updateSchoolMailRules({
        [field]: (rules[field] || []).filter((x) => x !== item),
      });
      setRules(updated);
    } catch (e: any) {
      setError(e?.message || 'Kural silinemedi.');
    }
  };

  const active = Boolean(status?.watcher_running) || status?.status === 'dinleniyor';

  return (
    <section
      className="rounded-xl p-5"
      style={{
        background: 'var(--color-surface, var(--color-bg-secondary))',
        border: '1px solid var(--color-border)',
      }}
    >
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div className="flex items-center gap-2.5">
          <Mail size={18} style={{ color: 'var(--color-accent)' }} />
          <div>
            <h2 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>
              Okul E-Posta Dinleyici
            </h2>
            <p className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
              {status?.username || 'Gazi E-Posta'} · {CONN_LABELS[status?.connection_type || ''] || status?.connection_type || '—'}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <span
            className="text-[11px] font-medium px-2.5 py-1 rounded-full"
            style={{
              background: active ? 'rgba(16,185,129,0.14)' : 'rgba(245,158,11,0.14)',
              color: active ? '#10b981' : '#f59e0b',
            }}
          >
            {active ? 'Aktif Dinlemede' : status?.status || 'Beklemede'}
          </span>
          <button
            onClick={handleCheckNow}
            disabled={checking || loading}
            className="inline-flex items-center gap-1.5 text-xs font-medium px-3 py-1.5 rounded-lg cursor-pointer disabled:opacity-50"
            style={{
              background: 'var(--color-accent)',
              color: '#fff',
            }}
          >
            <RefreshCw size={12} className={checking ? 'animate-spin' : ''} />
            Şimdi Kontrol Et
          </button>
        </div>
      </div>

      {error && (
        <div className="text-xs mb-3 px-3 py-2 rounded-lg" style={{ background: 'rgba(239,68,68,0.12)', color: '#ef4444' }}>
          {error}
        </div>
      )}
      {feedback && (
        <div className="text-xs mb-3 px-3 py-2 rounded-lg" style={{ background: 'rgba(16,185,129,0.12)', color: '#10b981' }}>
          {feedback}
        </div>
      )}

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 mb-4 text-xs">
        <div className="rounded-lg p-2.5" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)' }}>
          <div style={{ color: 'var(--color-text-tertiary)' }}>Hoca Maili</div>
          <div className="text-base font-semibold mt-0.5" style={{ color: 'var(--color-text)' }}>
            {status?.total_professor_mails ?? 0}
          </div>
        </div>
        <div className="rounded-lg p-2.5" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)' }}>
          <div style={{ color: 'var(--color-text-tertiary)' }}>Elenen Duyuru</div>
          <div className="text-base font-semibold mt-0.5" style={{ color: 'var(--color-text)' }}>
            {status?.filtered_announcements_count ?? 0}
          </div>
        </div>
        <div className="rounded-lg p-2.5 col-span-2" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)' }}>
          <div style={{ color: 'var(--color-text-tertiary)' }}>Son Kontrol</div>
          <div className="text-xs font-mono mt-1 truncate" style={{ color: 'var(--color-text-secondary)' }}>
            {status?.last_check_at ? new Date(status.last_check_at).toLocaleString('tr-TR') : 'Henüz yok'}
          </div>
        </div>
      </div>

      {/* Son Hoca Mailleri */}
      <div className="mb-4">
        <h3 className="text-xs font-semibold uppercase tracking-wide mb-2" style={{ color: 'var(--color-text-tertiary)' }}>
          Son Gelen Hoca Mailleri
        </h3>
        {(!status?.recent_professor_mails || status.recent_professor_mails.length === 0) ? (
          <div className="text-xs py-3 px-3 rounded-lg" style={{ background: 'var(--color-bg)', color: 'var(--color-text-tertiary)' }}>
            Henüz yakalanmış hoca maili yok. Yeni hoca maili geldiğinde saniyeler içinde burada ve Telegram&apos;da görünür.
          </div>
        ) : (
          <div className="flex flex-col gap-2 max-h-56 overflow-y-auto">
            {status.recent_professor_mails.map((m) => (
              <div
                key={`${m.uid}-${m.message_id}`}
                className="rounded-lg p-3 text-xs"
                style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)' }}
              >
                <div className="flex items-center justify-between gap-2 mb-1">
                  <span className="font-semibold" style={{ color: 'var(--color-text)' }}>
                    {m.professor_name} hoca
                  </span>
                  <div className="flex items-center gap-1.5">
                    {m.is_quiz_or_extra_exam && (
                      <span
                        className="px-2 py-0.5 rounded-full text-[10px] font-semibold"
                        style={{ background: 'rgba(168,85,247,0.18)', color: '#c084fc' }}
                      >
                        Mailden Quiz
                      </span>
                    )}
                    <span style={{ color: 'var(--color-text-tertiary)' }}>
                      {m.received_at ? new Date(m.received_at).toLocaleString('tr-TR') : ''}
                    </span>
                  </div>
                </div>
                <div style={{ color: 'var(--color-text-secondary)' }}>{m.summary}</div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Beyaz / Kara Liste Yönetimi */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div>
          <div className="flex items-center gap-1.5 text-xs font-medium mb-1.5" style={{ color: 'var(--color-text-secondary)' }}>
            <ShieldCheck size={13} style={{ color: '#10b981' }} />
            Hoca Beyaz Listesi
          </div>
          <div className="flex gap-1.5 mb-2">
            <input
              value={newWhite}
              onChange={(e) => setNewWhite(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') void handleAddRule('professor_whitelist', newWhite); }}
              placeholder="ornek.hoca@gazi.edu.tr"
              className="flex-1 px-2.5 py-1.5 text-xs rounded-lg outline-none"
              style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
            />
            <button
              onClick={() => void handleAddRule('professor_whitelist', newWhite)}
              className="px-2.5 py-1.5 rounded-lg text-xs cursor-pointer"
              style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
              title="Ekle"
            >
              <Plus size={13} />
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {(rules?.professor_whitelist || []).map((item) => (
              <span
                key={item}
                className="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-md"
                style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text-secondary)' }}
              >
                {item}
                <button onClick={() => void handleRemoveRule('professor_whitelist', item)} className="cursor-pointer opacity-70 hover:opacity-100">
                  <X size={11} />
                </button>
              </span>
            ))}
          </div>
        </div>

        <div>
          <div className="flex items-center gap-1.5 text-xs font-medium mb-1.5" style={{ color: 'var(--color-text-secondary)' }}>
            <Ban size={13} style={{ color: '#f59e0b' }} />
            Engellenen Duyuru Adresleri
          </div>
          <div className="flex gap-1.5 mb-2">
            <input
              value={newBlack}
              onChange={(e) => setNewBlack(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') void handleAddRule('announcement_blacklist', newBlack); }}
              placeholder="duyuru@gazi.edu.tr"
              className="flex-1 px-2.5 py-1.5 text-xs rounded-lg outline-none"
              style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
            />
            <button
              onClick={() => void handleAddRule('announcement_blacklist', newBlack)}
              className="px-2.5 py-1.5 rounded-lg text-xs cursor-pointer"
              style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
              title="Ekle"
            >
              <Plus size={13} />
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5 max-h-24 overflow-y-auto">
            {(rules?.announcement_blacklist || []).map((item) => (
              <span
                key={item}
                className="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-md"
                style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text-secondary)' }}
              >
                {item}
                <button onClick={() => void handleRemoveRule('announcement_blacklist', item)} className="cursor-pointer opacity-70 hover:opacity-100">
                  <X size={11} />
                </button>
              </span>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
