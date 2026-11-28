import { useCallback, useEffect, useState } from 'react';
import { Calendar, GraduationCap, Utensils, Send, Plus, Trash2, RefreshCw } from 'lucide-react';
import {
  fetchCampusDining,
  fetchCampusExams,
  fetchCampusSchedule,
  triggerCampusTestNotify,
  updateCampusDining,
  updateCampusExams,
  updateCampusSchedule,
} from '../../lib/api';
import type {
  CampusDiningResponse,
  CampusExamEntry,
  ScheduleCourseEntry,
} from '../../lib/api';

const DAYS: Array<{ key: string; label: string }> = [
  { key: 'pazartesi', label: 'Pazartesi' },
  { key: 'sali', label: 'Salı' },
  { key: 'carsamba', label: 'Çarşamba' },
  { key: 'persembe', label: 'Perşembe' },
  { key: 'cuma', label: 'Cuma' },
  { key: 'cumartesi', label: 'Cumartesi' },
  { key: 'pazar', label: 'Pazar' },
];

export function CampusAssistantCard() {
  const [tab, setTab] = useState<'schedule' | 'exams' | 'dining'>('schedule');
  const [days, setDays] = useState<Record<string, ScheduleCourseEntry[]>>({});
  const [selectedDay, setSelectedDay] = useState<string>('pazartesi');
  const [exams, setExams] = useState<CampusExamEntry[]>([]);
  const [dining, setDining] = useState<CampusDiningResponse | null>(null);
  const [diningUrl, setDiningUrl] = useState('');
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);

  // Ders ekleme formu
  const [cCode, setCCode] = useState('');
  const [cName, setCName] = useState('');
  const [cStart, setCStart] = useState('');
  const [cEnd, setCEnd] = useState('');
  const [cRoom, setCRoom] = useState('');

  // Sınav ekleme formu
  const [eCode, setECode] = useState('');
  const [eName, setEName] = useState('');
  const [eType, setEType] = useState<CampusExamEntry['exam_type']>('vize');
  const [eDate, setEDate] = useState('');
  const [eTime, setETime] = useState('');
  const [eRoom, setERoom] = useState('');

  const loadAll = useCallback(async () => {
    try {
      const [s, ex, dn] = await Promise.all([
        fetchCampusSchedule(),
        fetchCampusExams(true),
        fetchCampusDining(false),
      ]);
      setDays(s.days || {});
      setExams(ex);
      setDining(dn);
      setDiningUrl(dn.config?.url || '');
      setErr('');
    } catch (e: any) {
      setErr(e?.message || 'Kampüs verileri yüklenemedi.');
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleAddCourse = async () => {
    if (!cCode.trim() && !cName.trim()) return;
    setBusy(true);
    try {
      const curList = days[selectedDay] || [];
      const nextDays = {
        ...days,
        [selectedDay]: [
          ...curList,
          {
            course_code: cCode.trim(),
            course_name: cName.trim(),
            start_time: cStart.trim(),
            end_time: cEnd.trim(),
            room: cRoom.trim(),
            instructor: '',
            notes: '',
          },
        ],
      };
      const updated = await updateCampusSchedule(nextDays);
      setDays(updated.days || {});
      setCCode('');
      setCName('');
      setCStart('');
      setCEnd('');
      setCRoom('');
      setMsg('Ders programa eklendi.');
    } catch (e: any) {
      setErr(e?.message || 'Ders eklenemedi.');
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteCourse = async (idx: number) => {
    setBusy(true);
    try {
      const curList = days[selectedDay] || [];
      const nextDays = {
        ...days,
        [selectedDay]: curList.filter((_, i) => i !== idx),
      };
      const updated = await updateCampusSchedule(nextDays);
      setDays(updated.days || {});
    } catch (e: any) {
      setErr(e?.message || 'Ders silinemedi.');
    } finally {
      setBusy(false);
    }
  };

  const handleAddExam = async () => {
    if ((!eCode.trim() && !eName.trim()) || !eDate.trim()) return;
    setBusy(true);
    try {
      const next = await updateCampusExams([
        ...exams,
        {
          course_code: eCode.trim(),
          course_name: eName.trim(),
          exam_type: eType,
          date: eDate.trim(),
          time: eTime.trim(),
          room: eRoom.trim(),
          topics: '',
          source: 'manual',
        },
      ]);
      setExams(next);
      setECode('');
      setEName('');
      setEDate('');
      setETime('');
      setERoom('');
      setMsg('Sınav takvime eklendi.');
    } catch (e: any) {
      setErr(e?.message || 'Sınav eklenemedi.');
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteExam = async (id: string) => {
    setBusy(true);
    try {
      const next = await updateCampusExams(exams.filter((x) => x.id !== id));
      setExams(next);
    } catch (e: any) {
      setErr(e?.message || 'Sınav silinemedi.');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveDining = async () => {
    setBusy(true);
    setMsg('');
    try {
      const updated = await updateCampusDining({ url: diningUrl.trim() });
      setDining(updated);
      setMsg('Yemekhane linki kaydedildi ve menü yenilendi.');
    } catch (e: any) {
      setErr(e?.message || 'Yemekhane kaydedilemedi.');
    } finally {
      setBusy(false);
    }
  };

  const handleTestNotify = async (kind: 'schedule' | 'dining') => {
    setBusy(true);
    setMsg('');
    setErr('');
    try {
      const res = await triggerCampusTestNotify(kind);
      if (res.sent) {
        setMsg(
          kind === 'schedule'
            ? '07:00 ders programı bildirimi Telegram’a gönderildi.'
            : '11:00 yemekhane bildirimi Telegram’a gönderildi.',
        );
      } else {
        setErr(res.error || 'Bildirim gönderilemedi.');
      }
    } catch (e: any) {
      setErr(e?.message || 'Test bildirimi başarısız.');
    } finally {
      setBusy(false);
    }
  };

  const dayCourses = days[selectedDay] || [];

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
          <GraduationCap size={18} style={{ color: 'var(--color-accent)' }} />
          <div>
            <h2 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>
              Mamed Kampüs Asistanı
            </h2>
            <p className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
              07:00 Ders Programı · Sınav &amp; Mailden Quiz Takibi · 11:00 Okul Yemeği
            </p>
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          {[
            { id: 'schedule' as const, label: 'Ders Programı', icon: Calendar },
            { id: 'exams' as const, label: 'Sınav & Quiz', icon: GraduationCap },
            { id: 'dining' as const, label: 'Yemekhane', icon: Utensils },
          ].map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              onClick={() => setTab(id)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer"
              style={{
                background: tab === id ? 'var(--color-accent)' : 'var(--color-bg)',
                color: tab === id ? '#fff' : 'var(--color-text-secondary)',
                border: '1px solid var(--color-border)',
              }}
            >
              <Icon size={12} />
              {label}
            </button>
          ))}
        </div>
      </div>

      {err && (
        <div className="text-xs mb-3 px-3 py-2 rounded-lg" style={{ background: 'rgba(239,68,68,0.12)', color: '#ef4444' }}>
          {err}
        </div>
      )}
      {msg && (
        <div className="text-xs mb-3 px-3 py-2 rounded-lg" style={{ background: 'rgba(16,185,129,0.12)', color: '#10b981' }}>
          {msg}
        </div>
      )}

      {tab === 'schedule' && (
        <div>
          <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
            <div className="flex flex-wrap gap-1.5">
              {DAYS.map((d) => (
                <button
                  key={d.key}
                  onClick={() => setSelectedDay(d.key)}
                  className="px-2.5 py-1 rounded-md text-xs cursor-pointer"
                  style={{
                    background: selectedDay === d.key ? 'var(--color-accent-subtle)' : 'var(--color-bg)',
                    color: selectedDay === d.key ? 'var(--color-accent)' : 'var(--color-text-secondary)',
                    border: selectedDay === d.key ? '1px solid var(--color-accent)' : '1px solid var(--color-border)',
                  }}
                >
                  {d.label} ({(days[d.key] || []).length})
                </button>
              ))}
            </div>
            <button
              onClick={() => void handleTestNotify('schedule')}
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer"
              style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
            >
              <Send size={12} />
              07:00 Bildirimini Test Et
            </button>
          </div>

          <div className="flex flex-col gap-2 mb-3">
            {dayCourses.length === 0 ? (
              <div className="text-xs py-3 px-3 rounded-lg" style={{ background: 'var(--color-bg)', color: 'var(--color-text-tertiary)' }}>
                Bu gün için kayıtlı ders yok.
              </div>
            ) : (
              dayCourses.map((c, idx) => (
                <div
                  key={`${c.course_code}-${c.start_time}-${idx}`}
                  className="flex items-center justify-between gap-2 rounded-lg px-3 py-2 text-xs"
                  style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)' }}
                >
                  <div>
                    <span className="font-mono font-semibold mr-2" style={{ color: 'var(--color-accent)' }}>
                      {c.start_time}-{c.end_time}
                    </span>
                    <span className="font-semibold" style={{ color: 'var(--color-text)' }}>
                      {c.course_code} {c.course_name}
                    </span>
                    <span className="ml-2" style={{ color: 'var(--color-text-tertiary)' }}>
                      {c.room} {c.instructor ? `· ${c.instructor}` : ''}
                    </span>
                  </div>
                  <button
                    onClick={() => void handleDeleteCourse(idx)}
                    className="p-1 opacity-70 hover:opacity-100 cursor-pointer"
                    style={{ color: '#ef4444' }}
                    title="Dersi Sil"
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              ))
            )}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-6 gap-2">
            <input value={cCode} onChange={(e) => setCCode(e.target.value)} placeholder="Kod (ME309)" className="px-2.5 py-1.5 text-xs rounded-lg outline-none" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
            <input value={cName} onChange={(e) => setCName(e.target.value)} placeholder="Ders Adı" className="px-2.5 py-1.5 text-xs rounded-lg outline-none sm:col-span-2" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
            <input value={cStart} onChange={(e) => setCStart(e.target.value)} placeholder="Başlangıç (13:30)" className="px-2.5 py-1.5 text-xs rounded-lg outline-none" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
            <input value={cEnd} onChange={(e) => setCEnd(e.target.value)} placeholder="Bitiş (15:20)" className="px-2.5 py-1.5 text-xs rounded-lg outline-none" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
            <div className="flex gap-1.5">
              <input value={cRoom} onChange={(e) => setCRoom(e.target.value)} placeholder="Derslik" className="w-full px-2.5 py-1.5 text-xs rounded-lg outline-none" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
              <button onClick={() => void handleAddCourse()} disabled={busy} className="px-2.5 py-1.5 rounded-lg text-xs cursor-pointer" style={{ background: 'var(--color-accent)', color: '#fff' }}>
                <Plus size={14} />
              </button>
            </div>
          </div>
        </div>
      )}

      {tab === 'exams' && (
        <div>
          <div className="flex flex-col gap-2 mb-3">
            {exams.length === 0 ? (
              <div className="text-xs py-3 px-3 rounded-lg" style={{ background: 'var(--color-bg)', color: 'var(--color-text-tertiary)' }}>
                Henüz kayıtlı sınav veya quiz yok. Takvimini yüklediğinde veya hoca maille quiz duyurduğunda burada görünür.
              </div>
            ) : (
              exams.map((ex) => (
                <div
                  key={ex.id}
                  className="flex items-center justify-between gap-2 rounded-lg px-3 py-2 text-xs"
                  style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)' }}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold" style={{ color: 'var(--color-text)' }}>
                      {ex.course_code} {ex.course_name}
                    </span>
                    <span className="px-2 py-0.5 rounded-full text-[10px]" style={{ background: 'var(--color-accent-subtle)', color: 'var(--color-accent)' }}>
                      {ex.exam_type_label || ex.exam_type}
                    </span>
                    {ex.source === 'mail_quiz' && (
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold" style={{ background: 'rgba(168,85,247,0.18)', color: '#c084fc' }}>
                        Mailden Quiz
                      </span>
                    )}
                    <span style={{ color: 'var(--color-text-secondary)' }}>
                      {ex.date} {ex.time} {ex.room ? `· ${ex.room}` : ''}
                    </span>
                    {ex.days_remaining_text && (
                      <span style={{ color: 'var(--color-text-tertiary)' }}>({ex.days_remaining_text})</span>
                    )}
                  </div>
                  <button onClick={() => void handleDeleteExam(ex.id)} className="p-1 opacity-70 hover:opacity-100 cursor-pointer" style={{ color: '#ef4444' }}>
                    <Trash2 size={13} />
                  </button>
                </div>
              ))
            )}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-6 gap-2">
            <input value={eCode} onChange={(e) => setECode(e.target.value)} placeholder="Ders Kodu" className="px-2.5 py-1.5 text-xs rounded-lg outline-none" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
            <input value={eName} onChange={(e) => setEName(e.target.value)} placeholder="Ders Adı" className="px-2.5 py-1.5 text-xs rounded-lg outline-none" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
            <select value={eType} onChange={(e) => setEType(e.target.value as CampusExamEntry['exam_type'])} className="px-2.5 py-1.5 text-xs rounded-lg outline-none" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}>
              <option value="vize">Vize</option>
              <option value="final">Final</option>
              <option value="quiz">Quiz</option>
              <option value="lab">Lab Sınavı</option>
              <option value="butunleme">Bütünleme</option>
            </select>
            <input type="date" value={eDate} onChange={(e) => setEDate(e.target.value)} className="px-2.5 py-1.5 text-xs rounded-lg outline-none" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
            <input value={eTime} onChange={(e) => setETime(e.target.value)} placeholder="Saat (10:00)" className="px-2.5 py-1.5 text-xs rounded-lg outline-none" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
            <div className="flex gap-1.5">
              <input value={eRoom} onChange={(e) => setERoom(e.target.value)} placeholder="Derslik" className="w-full px-2.5 py-1.5 text-xs rounded-lg outline-none" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
              <button onClick={() => void handleAddExam()} disabled={busy} className="px-2.5 py-1.5 rounded-lg text-xs cursor-pointer" style={{ background: 'var(--color-accent)', color: '#fff' }}>
                <Plus size={14} />
              </button>
            </div>
          </div>
        </div>
      )}

      {tab === 'dining' && (
        <div>
          <div className="flex flex-wrap gap-2 mb-3">
            <input
              value={diningUrl}
              onChange={(e) => setDiningUrl(e.target.value)}
              placeholder="https://mediko.gazi.edu.tr/view/page/20412/yemek-listesi"
              className="flex-1 min-w-[220px] px-3 py-1.5 text-xs rounded-lg outline-none"
              style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
            />
            <button
              onClick={() => void handleSaveDining()}
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer"
              style={{ background: 'var(--color-accent)', color: '#fff' }}
            >
              <RefreshCw size={12} />
              Kaydet ve Yenile
            </button>
            <button
              onClick={() => void handleTestNotify('dining')}
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer"
              style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
            >
              <Send size={12} />
              11:00 Bildirimini Test Et
            </button>
          </div>

          <div className="rounded-lg p-3 text-xs" style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)' }}>
            {dining?.menu?.available && dining.menu.items.length > 0 ? (
              <div>
                <div className="font-semibold mb-1.5" style={{ color: 'var(--color-text)' }}>
                  {dining.menu.date} Yemek Menüsü
                </div>
                <ul className="list-disc pl-4 space-y-1" style={{ color: 'var(--color-text-secondary)' }}>
                  {dining.menu.items.map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              </div>
            ) : (
              <div style={{ color: 'var(--color-text-tertiary)' }}>
                {dining?.menu?.reason || 'Bugün için yayınlanmış yemek menüsü bulunmuyor.'}
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
