import React, { useState } from 'react';
import { Calendar, Clock, FileText, CheckCircle2, Star, UserCheck, MessageSquare } from 'lucide-react';
import { Badge } from '../../components/common/Badge';
import { Button } from '../../components/common/Button';
import { formatDateTime } from '../../api/client';
import { InterviewAgenda } from './FeedbackDetail';

export function MyInterviewsView({ interviews: allInterviews = [], onOpenFeedback, onOpenCandidate, onScheduleAdHoc, isLoading }) {
  const [filter, setFilter] = useState('all');
  const isDone = (i) => ['Completed', 'Cleared', 'Rejected', 'Under Review'].includes(i.status);
  const matches = { all: () => true, pending: (i) => !isDone(i), done: isDone };
  const options = [
    { id: 'all', label: 'All' },
    { id: 'pending', label: 'Needs feedback' },
    { id: 'done', label: 'Feedback in' },
  ];
  const interviews = allInterviews.filter(matches[filter]);
  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-2xl sm:text-3xl font-heading font-bold text-brand-black dark:text-slate-50 tracking-tight">Scheduled Interviews</h2>
          <p className="text-sm text-brand-grey">View upcoming candidates, review resumes inline, and submit 1-click scorecards.</p>
        </div>
        {onScheduleAdHoc && (
          <Button 
            icon={Calendar} 
            onClick={onScheduleAdHoc}
          >
            Schedule Interview
          </Button>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filter interviews">
        {options.map((o) => {
          const on = filter === o.id;
          return (
            <button
              key={o.id}
              type="button"
              aria-pressed={on}
              onClick={() => setFilter(o.id)}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-label font-semibold transition-colors ${on ? 'border-accent bg-accent-soft text-accent-hover dark:bg-accent/20 dark:text-red-100' : 'border-gray-200 dark:border-slate-700 text-gray-700 dark:text-slate-200 hover:border-gray-400 dark:hover:border-slate-500'}`}
            >
              {o.label}
              <span className="font-bold">{allInterviews.filter(matches[o.id]).length}</span>
            </button>
          );
        })}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 2xl:grid-cols-3 gap-4">
        {interviews.length === 0 ? (
          <div className="col-span-full py-12 text-center border border-dashed border-gray-200 dark:border-slate-700 rounded-2xl bg-white dark:bg-slate-800/40">
            <Calendar className="h-8 w-8 text-slate-600 mx-auto mb-2" />
            <p className="text-sm font-semibold text-brand-grey">{allInterviews.length === 0 ? 'No scheduled interviews assigned' : 'No interviews match this filter.'}</p>
          </div>
        ) : (
          interviews.map((item) => (
            <div
              key={item.interview_id}
              className="glass-panel rounded-2xl p-5 border border-gray-200 dark:border-slate-700 space-y-4 hover:border-accent/40 transition-all"
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="text-base font-bold text-brand-black dark:text-slate-50 tracking-tight">{item.applicant_name}</h3>
                  <p className="text-sm text-brand-grey font-semibold mt-0.5">{item.job_title}</p>
                </div>
                <Badge variant={['Completed', 'Cleared'].includes(item.status) ? 'success' : 'primary'}>
                  {item.status || 'Scheduled'}
                </Badge>
              </div>

              <div className="bg-gray-50 dark:bg-slate-900/70 p-3 rounded-xl border border-gray-200 dark:border-slate-700 flex items-center gap-3 text-sm text-gray-700 dark:text-slate-200">
                <Clock className="h-4 w-4 text-brand-red shrink-0" />
                <span className="font-semibold">{formatDateTime(item.scheduled_on)}</span>
              </div>

              <InterviewAgenda text={item.agenda} />

              <div className="flex items-center justify-between pt-2 border-t border-gray-200 dark:border-slate-700">
                {item.resume_attachment ? (
                  <a
                    href={item.resume_attachment}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 text-sm font-semibold text-brand-grey hover:text-brand-red"
                  >
                    <FileText className="h-4 w-4" />
                    <span>View CV</span>
                  </a>
                ) : (
                  <span className="text-sm text-gray-500 dark:text-slate-400">No CV</span>
                )}

                <div className="flex gap-2">
                  {onOpenCandidate && (
                    <Button
                      size="sm"
                      variant="outline"
                      icon={UserCheck}
                      onClick={() => onOpenCandidate(item.applicant_id)}
                    >
                      View Candidate
                    </Button>
                  )}
                  {['Completed', 'Cleared', 'Rejected', 'Under Review'].includes(item.status) ? (
                    <span data-testid="feedback-done" className="inline-flex items-center gap-1.5 px-1 text-sm font-semibold text-emerald-700 dark:text-emerald-400">
                      <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                      Feedback submitted
                    </span>
                  ) : (
                    <Button
                      size="sm"
                      variant="primary"
                      icon={MessageSquare}
                      onClick={() => onOpenFeedback(item)}
                    >
                      Submit Feedback
                    </Button>
                  )}
                </div>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
