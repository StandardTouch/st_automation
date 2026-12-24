import React from 'react';
import { StickyNote } from 'lucide-react';
import { formatDateTime } from '../../api/client';

const STAGE_TONE = {
  Rejected: 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-500/10 dark:text-rose-300 dark:border-rose-500/30',
  'Talent Pool / Bench': 'bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-500/10 dark:text-amber-300 dark:border-amber-500/30',
  Selected: 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-300 dark:border-emerald-500/30',
};
const DEFAULT_TONE = 'bg-gray-50 text-gray-700 border-gray-200 dark:bg-slate-700/40 dark:text-slate-200 dark:border-slate-600';

/** Group entries by stage, keeping the order in which each stage first appeared. */
export function groupNotesByStage(entries) {
  const order = [];
  const byStage = {};
  (entries || []).forEach((e) => {
    if (!byStage[e.stage]) { byStage[e.stage] = []; order.push(e.stage); }
    byStage[e.stage].push(e);
  });
  return order.map((stage) => ({ stage, items: byStage[stage] }));
}

/** Notes and decisions HR recorded for a candidate, grouped by stage. Renders nothing when empty. */
export function NotesTimeline({ entries }) {
  const groups = groupNotesByStage(entries);
  if (groups.length === 0) return null;
  return (
    <div className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-2xl p-5 shadow-sm space-y-3" data-testid="notes-timeline">
      <h3 className="text-sm font-bold text-gray-900 dark:text-slate-50 flex items-center gap-2">
        <StickyNote className="h-4 w-4 text-brand-red" />
        <span>Notes &amp; Decisions</span>
      </h3>
      <div className="space-y-4">
        {groups.map(({ stage, items }) => (
          <div key={stage}>
            <span className={`inline-block text-caption font-bold px-2 py-0.5 rounded-full border ${STAGE_TONE[stage] || DEFAULT_TONE}`}>{stage}</span>
            <ul className="mt-2 space-y-2">
              {items.map((e, i) => (
                <li key={i} className="rounded-xl border border-gray-100 dark:border-slate-700 bg-gray-50 dark:bg-slate-900/50 px-3 py-2">
                  <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                    <span className="text-label font-semibold text-gray-900 dark:text-slate-50">{e.label}{e.by ? ` by ${e.by}` : ''}</span>
                    <span className="text-caption text-gray-500 dark:text-slate-400">{formatDateTime(e.at)}</span>
                  </div>
                  <p className={`text-label mt-1 whitespace-pre-line break-words ${e.note ? 'text-gray-700 dark:text-slate-200' : 'text-gray-400 dark:text-slate-500 italic'}`}>
                    {e.note || 'No note added.'}
                  </p>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </div>
  );
}
