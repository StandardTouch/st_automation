import React, { useCallback, useEffect, useState } from 'react';
import { RefreshCw, Search, Star, ShieldCheck, Paperclip, ChevronLeft, ChevronRight } from 'lucide-react';
import { feedbackApi } from '../../api/feedbackApi';
import { Button } from '../../components/common/Button';
import { DialogA11y } from '../../components/common/DialogA11y';
import { useToast } from '../../components/common/Toast';
import { FEEDBACK_CATEGORIES } from './FeedbackLandingView';

const STATUSES = ['All', 'Open', 'In Review', 'Resolved'];
const PAGE_SIZE = 25;

// Stored text can arrive HTML-entity-escaped; decode for display only and render as text.
const decode = (v) => {
  if (typeof v !== 'string' || !v.includes('&')) return v;
  return new DOMParser().parseFromString(v, 'text/html').documentElement.textContent || v;
};

const statusStyle = (s) => ({
  Open: 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/50 dark:border-rose-800 dark:text-rose-300',
  'In Review': 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/50 dark:border-amber-800 dark:text-amber-300',
  Resolved: 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/50 dark:border-emerald-800 dark:text-emerald-300',
}[s] || 'bg-gray-100 text-gray-700 border-gray-200');

// HR-only inbox of every feedback record. Anonymous senders arrive already blanked from the server.
export function AllFeedbackView({ selectedCompany }) {
  const { addToast } = useToast();
  const [data, setData] = useState({ items: [], total: 0, status_counts: {} });
  const [status, setStatus] = useState('All');
  const [category, setCategory] = useState('All');
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => { const t = setTimeout(() => { setQuery(search.trim()); setPage(1); }, 300); return () => clearTimeout(t); }, [search]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await feedbackApi.getAllFeedback({ company: selectedCompany || undefined, status, feedback_type: category, search: query, page, page_size: PAGE_SIZE });
      setData(res.message || res.data || res);
    } catch (err) {
      addToast(err.message || 'Could not load feedback', 'error');
    } finally {
      setLoading(false);
    }
  }, [selectedCompany, status, category, query, page, addToast]);

  useEffect(() => { load(); }, [load]);

  const changeStatus = async (next) => {
    setSaving(true);
    try {
      await feedbackApi.updateFeedbackStatus(selected.name, next);
      setSelected({ ...selected, status: next });
      addToast(`Marked ${next}`, 'success');
      load();
    } catch (err) {
      addToast(err.message || 'Could not update status', 'error');
    } finally {
      setSaving(false);
    }
  };

  const counts = data.status_counts || {};
  const totalAll = Object.values(counts).reduce((a, b) => a + b, 0);
  const pages = Math.max(1, Math.ceil((data.total || 0) / PAGE_SIZE));
  const select = 'bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl px-3 py-2 text-sm text-gray-800 dark:text-slate-100 focus:outline-none focus:border-accent';

  return (
    <div className="space-y-5 max-w-6xl mx-auto pb-12">
      <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl sm:text-3xl font-heading font-extrabold text-brand-black dark:text-slate-50 tracking-tight">All Feedbacks</h1>
          <p className="text-sm text-brand-grey dark:text-slate-400">Every feedback submitted across the company. Anonymous senders stay anonymous.</p>
        </div>
        <Button variant="outline" size="sm" icon={RefreshCw} isLoading={loading} onClick={load}>Refresh</Button>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {STATUSES.map((s) => {
          const n = s === 'All' ? totalAll : (counts[s] || 0);
          const on = status === s;
          return (
            <button key={s} type="button" aria-pressed={on} onClick={() => { setStatus(s); setPage(1); }}
              className={`px-4 py-2 rounded-xl text-xs font-bold flex items-center gap-2 cursor-pointer transition-all ${on ? 'bg-accent text-white shadow-md' : 'bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 text-brand-grey hover:text-brand-black dark:hover:text-white'}`}>
              {s}<span className={`px-1.5 py-0.5 rounded-md text-xs ${on ? 'bg-white/20' : 'bg-gray-100 dark:bg-slate-700'}`}>{n}</span>
            </button>
          );
        })}
        <div className="flex-1" />
        <select aria-label="Category" value={category} onChange={(e) => { setCategory(e.target.value); setPage(1); }} className={select}>
          <option value="All">All categories</option>
          {FEEDBACK_CATEGORIES.map((c) => <option key={c.id} value={c.id}>{c.id}</option>)}
        </select>
        <div className="relative w-full sm:w-64">
          <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-brand-grey" />
          <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search title, text or sender…" aria-label="Search feedback" className={`${select} w-full pl-9`} />
        </div>
      </div>

      {data.items.length === 0 && !loading ? (
        <div className="bg-white dark:bg-slate-800 rounded-2xl border border-gray-200 dark:border-slate-700 p-12 text-center text-sm text-brand-grey" data-testid="all-feedback-empty">
          No feedback matches these filters.
        </div>
      ) : (
        <div className="bg-white dark:bg-slate-800 rounded-2xl border border-gray-200 dark:border-slate-700 divide-y divide-gray-100 dark:divide-slate-700 overflow-hidden" data-testid="all-feedback-list">
          {data.items.map((f) => (
            <button key={f.name} type="button" onClick={() => setSelected(f)}
              className="w-full text-left px-5 py-4 flex flex-col sm:flex-row sm:items-center gap-3 hover:bg-gray-50 dark:hover:bg-slate-700/40 cursor-pointer">
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-bold text-sm text-brand-black dark:text-slate-100 truncate max-w-full">{decode(f.title) || f.feedback_type}</span>
                  {f.is_anonymous ? <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-xs font-bold bg-gray-100 dark:bg-slate-700 text-gray-600 dark:text-slate-300"><ShieldCheck className="w-3 h-3 text-emerald-600" />Anonymous</span> : null}
                </div>
                <p className="text-xs text-brand-grey dark:text-slate-400 line-clamp-2 break-words">{decode(f.feedback)}</p>
                <div className="flex items-center gap-2 text-xs text-brand-grey flex-wrap">
                  <span className="font-semibold text-brand-red">{f.feedback_type}</span><span>•</span>
                  <span className="inline-flex items-center gap-1"><Star className="w-3 h-3 fill-amber-400 text-amber-400" />{f.rating}/5</span><span>•</span>
                  <span>{f.is_anonymous ? 'Anonymous' : (f.employee_name || 'Unknown sender')}{!f.is_anonymous && f.department ? ` · ${f.department}` : ''}</span><span>•</span>
                  <span>{f.date}</span>
                </div>
              </div>
              <span className={`shrink-0 self-start sm:self-center px-3 py-1 rounded-full text-xs font-bold border ${statusStyle(f.status)}`}>{f.status}</span>
            </button>
          ))}
        </div>
      )}

      {data.total > PAGE_SIZE && (
        <div className="flex items-center justify-between text-sm text-brand-grey">
          <span>{(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, data.total)} of {data.total}</span>
          <div className="flex items-center gap-2">
            <Button variant="outline" size="sm" icon={ChevronLeft} disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Prev</Button>
            <span>Page {page} / {pages}</span>
            <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage((p) => p + 1)}>Next <ChevronRight className="w-4 h-4 ml-1" /></Button>
          </div>
        </div>
      )}

      {selected && (
        <DialogA11y onClose={() => setSelected(null)}>
          <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 animate-fade-in">
            <div role="dialog" aria-modal="true" aria-label="Feedback details" className="bg-white dark:bg-slate-800 rounded-3xl border border-gray-200 dark:border-slate-700 max-w-lg w-full p-6 sm:p-8 space-y-5 shadow-xl max-h-[calc(100vh-2rem)] overflow-y-auto">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <span className={`px-2.5 py-0.5 rounded-full text-xs font-bold border ${statusStyle(selected.status)}`}>{selected.status}</span>
                  <h2 className="text-xl font-bold text-brand-black dark:text-slate-50 mt-2">{decode(selected.title) || selected.feedback_type}</h2>
                  <div className="text-xs text-brand-grey mt-1">
                    {selected.is_anonymous ? 'Anonymous' : (selected.employee_name || 'Unknown sender')} · {selected.date}
                  </div>
                </div>
                <button type="button" aria-label="Close" onClick={() => setSelected(null)} className="p-1 rounded-lg text-gray-400 hover:text-gray-600 hover:bg-gray-100 dark:hover:bg-slate-700">✕</button>
              </div>
              <div className="grid grid-cols-2 gap-4 p-4 rounded-xl bg-gray-50 dark:bg-slate-900/60 border border-gray-200 dark:border-slate-700 text-sm">
                <div><div className="text-micro font-bold text-brand-grey">Category</div><div className="font-semibold text-brand-black dark:text-slate-200">{selected.feedback_type}</div></div>
                <div><div className="text-micro font-bold text-brand-grey">Rating</div><div className="font-semibold text-amber-500">{selected.rating} / 5</div></div>
              </div>
              <div className="p-4 rounded-2xl bg-gray-50 dark:bg-slate-900/40 border border-gray-200 dark:border-slate-700/60 text-sm text-brand-black dark:text-slate-100 leading-relaxed whitespace-pre-wrap">{decode(selected.feedback)}</div>
              {selected.attachment && (
                <a href={selected.attachment} target="_blank" rel="noreferrer" className="inline-flex items-center gap-2 text-xs font-semibold text-brand-red hover:underline"><Paperclip className="w-3.5 h-3.5" />View uploaded file</a>
              )}
              <div className="pt-3 border-t border-gray-200 dark:border-slate-700">
                <div className="text-xs font-bold text-brand-grey mb-2">Set status</div>
                <div className="flex gap-2 flex-wrap">
                  {STATUSES.slice(1).map((s) => (
                    <Button key={s} size="sm" variant={selected.status === s ? 'primary' : 'outline'} disabled={saving || selected.status === s} onClick={() => changeStatus(s)}>{s}</Button>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </DialogA11y>
      )}
    </div>
  );
}
