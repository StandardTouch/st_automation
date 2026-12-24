import React from 'react';
import { Badge } from '../../components/common/Badge';

const REC_LABELS = {
  'Strong Hire': 'Strong Hire',
  Pass: 'Pass / Recommended',
  Hold: 'Hold / Need Another Round',
  Fail: 'Do Not Recommend',
};
const recVariant = (r) => (['Strong Hire', 'Strongly Recommend', 'Pass'].includes(r) ? 'success' : ['Fail', 'Do Not Recommend'].includes(r) ? 'danger' : 'warning');

function Score({ label, value }) {
  return (
    <div className="rounded-lg bg-gray-50 dark:bg-slate-900/60 border border-gray-100 dark:border-slate-700 px-3 py-2">
      <div className="text-caption font-semibold text-gray-500 dark:text-slate-400">{label}</div>
      <div className="text-label font-bold text-gray-900 dark:text-slate-50">{value ? `${value}/5` : 'Not rated'}</div>
    </div>
  );
}

/** One submitted interview feedback, laid out as labelled scores plus notes. */
export function FeedbackCard({ fb }) {
  const overall = fb.rating && fb.rating.includes('/') ? Number(fb.rating.split('/')[0]) : null;
  return (
    <div className="bg-white dark:bg-slate-800 p-3 rounded-lg border border-gray-100 dark:border-slate-700 space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-label font-bold text-gray-900 dark:text-slate-50 break-all">{fb.interviewer_name || fb.interviewer}</span>
        <Badge variant={recVariant(fb.result)}>{REC_LABELS[fb.result] || fb.result}</Badge>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
        <Score label="Overall" value={overall} />
        <Score label="Technical Competency" value={fb.tech_rating} />
        <Score label="Communication & Team Fit" value={fb.comm_rating} />
      </div>
      {fb.notes && (
        <div>
          <div className="text-caption font-semibold text-gray-500 dark:text-slate-400 mb-0.5">Feedback</div>
          <p className="text-label text-gray-700 dark:text-slate-200 whitespace-pre-line break-words">{fb.notes}</p>
        </div>
      )}
      {fb.conflict_explanation && (
        <div>
          <div className="text-caption font-semibold text-gray-500 dark:text-slate-400 mb-0.5">Why rating and recommendation differ</div>
          <p className="text-label text-gray-700 dark:text-slate-200 whitespace-pre-line break-words">{fb.conflict_explanation}</p>
        </div>
      )}
    </div>
  );
}

/** The agenda / instructions HR entered when scheduling. Renders nothing when empty. */
export function InterviewAgenda({ text, className = '' }) {
  if (!text) return null;
  return (
    <div className={`rounded-xl border border-amber-200 bg-amber-50 dark:bg-amber-950/20 dark:border-amber-800/40 p-3 ${className}`}>
      <div className="text-caption font-bold text-amber-800 dark:text-amber-300 mb-1">Agenda / instructions</div>
      <p className="text-label text-amber-900 dark:text-amber-100 whitespace-pre-line break-words">{text}</p>
    </div>
  );
}
