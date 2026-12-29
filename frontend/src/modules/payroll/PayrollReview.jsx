import React, { useEffect, useState } from 'react';
import { ArrowLeft, CheckCircle2, FileText, History } from 'lucide-react';
import { Badge } from '../../components/common/Badge';
import { Button } from '../../components/common/Button';
import { SlipCalculation } from './PayrollDialogs';
import { CATEGORY, EmployeeName, Figures, ListFilter, PayrollTable, SelectionBar, linkButton, people, useListFilter, useSelection } from './PayrollTable';
import { FailedAttempt, submitLabel } from './PayrollSubmission';
import { STATUS_VARIANT, money } from './money';

const TABS = ['ready', 'held', 'excluded', 'submitted', 'failed'];

export function PayrollReview({ review, page, focus, onBack, onViewSalarySlips }) {
  const { payroll } = page;
  const runs = payroll.submission?.runs || [];
  // One step at a time: supplementary runs wait until the main payroll beside them is submitted.
  const mains = runs.filter((r) => r.run_type !== 'Supplementary');
  const shown = mains.length ? mains : runs;
  const later = runs.filter((r) => !shown.includes(r)).reduce((n, r) => n + r.employees, 0);
  const failed = runs.map((run) => payroll.runs.find((r) => r.name === run.payroll_entry)?.status_label === 'Submission failed' && page.submissions.find((s) => s.payroll_entry === run.payroll_entry)).filter(Boolean);
  const [tab, setTab] = useState('all');
  const [expanded, setExpanded] = useState('');
  useEffect(() => { // show the employee that was just re-included or calculated again
    if (focus) { setTab(focus.category); setExpanded(focus.employee || ''); }
  }, [focus]);
  const cancelled = (payroll.cancelled || []).map((r) => ({ ...r, key: r.salary_slip, category: 'cancelled' }));
  const rows = tab === 'cancelled' ? cancelled : review.rows.filter((r) => tab === 'all' || r.category === tab);
  const { visible, filter } = useListFilter(rows);
  const selection = useSelection(visible.filter((r) => r.category !== 'cancelled' && page.canExclude(r)).map((r) => r.employee));
  const c = review.counts;
  const amount = (v) => (v == null ? '–' : money(v, payroll));
  const muted = (r) => (['excluded', 'cancelled'].includes(r.category) ? 'text-brand-grey' : '');
  const figure = (key) => (r) => <span className={`whitespace-nowrap ${muted(r)}`}>{amount(r[key])}</span>;
  const toggle = (r) => setExpanded((id) => (id === (r.key || r.employee) ? '' : r.key || r.employee));
  const tabs = [['all', 'All', review.rows.length], ...TABS.map((t) => [t, CATEGORY[t][0], c[t]]), ...(cancelled.length ? [['cancelled', 'Cancelled', cancelled.length]] : [])];

  const columns = [
    { label: 'Employee', render: (r) => (
      <>
        <EmployeeName row={{ ...r, employee: r.category === 'cancelled' ? r.salary_slip : null }} />
        {r.issue && <span className={`block mt-1 text-xs font-medium max-w-72 md:max-w-xs ${['held', 'failed'].includes(r.category) ? 'text-rose-700' : 'text-brand-grey'}`}>{r.issue}</span>}
      </>
    ) },
    { label: 'Employee ID', render: (r) => <span className="whitespace-nowrap">{r.employee}</span> },
    { label: 'Gross', right: true, render: figure('gross_pay') },
    { label: 'Deductions', right: true, render: figure('regular_deduction') },
    { label: 'Loan repayment', right: true, render: figure('loan_repayment') },
    { label: 'Net payable', right: true, render: (r) => <span className={`font-bold whitespace-nowrap ${muted(r) || (r.net_pay < 0 ? 'text-rose-700' : 'text-brand-black dark:text-slate-50')}`}>{amount(r.net_pay)}</span> },
    { label: 'Status', render: (r) => <Badge variant={CATEGORY[r.category][1]}>{CATEGORY[r.category][0]}</Badge> },
    { label: 'Actions', render: (r) => (
      <div className="flex flex-wrap justify-end md:justify-start gap-x-3 md:min-w-64">
        {r.salary_slip && <button type="button" className={linkButton} aria-expanded={expanded === (r.key || r.employee)} aria-label={`View Calculation of ${r.employee_name}`} onClick={() => toggle(r)}>View Calculation</button>}
        {/* Frappe does not print cancelled documents; their figures are under View Calculation. */}
        {r.salary_slip && !muted(r) && <button type="button" className={linkButton} aria-label={`View Salary Slip of ${r.employee_name}`} onClick={() => page.viewSlip(r)}>View Salary Slip</button>}
        {r.category !== 'cancelled' && (
          <>
            {page.canRecalculate(r) && <button type="button" className={linkButton} disabled={page.busy} aria-label={`Recalculate ${r.employee_name}`} onClick={() => page.recalculate(r)}>Recalculate</button>}
            {page.canReinclude(r) && <button type="button" className={linkButton} disabled={page.busy} aria-label={`Re-include ${r.employee_name}`} onClick={() => page.reinclude(r)}>Re-include</button>}
            {page.canExclude(r) && <button type="button" className={linkButton} aria-label={`Exclude ${r.employee_name}`} onClick={() => page.exclude([r])}>Exclude</button>}
          </>
        )}
        {page.can.view_exclusions && <button type="button" className={linkButton} aria-label={`View Exclusion History of ${r.employee_name}`} onClick={() => page.viewHistory(r)}>History</button>}
      </div>
    ) },
  ];

  return (
    <div className="space-y-6">
      <div className="glass-panel rounded-3xl p-6 sm:p-8 border space-y-6">
        <div className="flex flex-col lg:flex-row items-start lg:items-center justify-between gap-4">
          <div>
            <h3 className="text-xl font-heading font-bold text-brand-black dark:text-slate-50 flex flex-wrap items-center gap-2">
              <span>Payroll for {page.periodLabel}</span>
              {payroll.status_label && <span data-testid="payroll-status"><Badge variant={STATUS_VARIANT[payroll.status]}>{payroll.status_label}</Badge></span>}
            </h3>
            {payroll.draft_count > 0 && <p className="text-sm text-brand-grey">Draft amounts are provisional until official submission.</p>}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="secondary" icon={ArrowLeft} onClick={onBack}>Back</Button>
            <Button variant="secondary" icon={FileText} onClick={onViewSalarySlips}>All Salary Slips</Button>
            {page.submissions.length > 0 && <Button variant="secondary" icon={History} onClick={page.viewSubmissions}>Submission History</Button>}
            {shown.map((run) => (
              <Button key={run.payroll_entry} variant="primary" icon={CheckCircle2} disabled={!run.allowed || page.locked} aria-describedby={run.reason ? `reason-${run.payroll_entry}` : undefined} onClick={() => page.submit(run)}>{submitLabel(run, run.employees)}</Button>
            ))}
          </div>
        </div>
        {later > 0 && (
          <p data-testid="supplementary-later" className="rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-900/60 p-3 text-sm text-gray-700 dark:text-slate-200">
            {people(c.ready)} ready: {c.ready - later} in the main payroll and {later} in a supplementary payroll. Submit the main payroll first. The supplementary payroll can be submitted after it.
          </p>
        )}
        {shown.filter((r) => r.reason).map((r) => (
          <p key={r.payroll_entry} id={`reason-${r.payroll_entry}`} className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">{shown.length > 1 ? `${r.payroll_entry}: ` : ''}{r.reason}</p>
        ))}
        {failed.map((s) => <FailedAttempt key={s.name} submission={s} payroll={payroll} busy={page.busy} onRecalculate={page.can.prepare ? page.recalculateAll : undefined} />)}
        <section aria-label="Employees" data-testid="review-counts" className="space-y-2">
          <h4 className="text-sm font-bold text-brand-grey">Employees</h4>
          <Figures columns="grid-cols-2 sm:grid-cols-3 xl:grid-cols-6" items={[
            ['Employees reviewed', c.reviewed], ['Ready for submission', c.ready, c.ready ? 'text-emerald-700' : undefined], ['Held', c.held, c.held ? 'text-rose-700' : undefined],
            ['Manually excluded', c.excluded, c.excluded ? 'text-amber-700' : undefined], ['Already submitted', c.submitted], ['Failed', c.failed, c.failed ? 'text-rose-700' : undefined],
          ]} />
        </section>
        <section aria-label="New payable amounts" data-testid="review-payable" className="space-y-2">
          <h4 className="text-sm font-bold text-brand-grey">New payable for the {people(c.ready).toLowerCase()} ready for submission</h4>
          <Figures columns="grid-cols-1 sm:grid-cols-2 xl:grid-cols-4" items={[
            ['Gross earnings', amount(review.payable.gross_pay)], ['Regular deductions', amount(review.payable.regular_deduction)],
            ['Loan repayments', amount(review.payable.loan_repayment)], ['Net payable', amount(review.payable.net_pay), 'text-emerald-700'],
          ]} />
        </section>
      </div>

      <div className="glass-panel rounded-2xl border p-5 space-y-4">
        <div role="group" aria-label="Show employees" className="flex flex-wrap gap-2 border-b border-gray-200 dark:border-slate-700 pb-3">
          {tabs.map(([id, label, n]) => (
            <button key={id} type="button" aria-pressed={tab === id} onClick={() => { setTab(id); setExpanded(''); }}
              className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-xl text-sm font-bold transition-colors ${tab === id ? 'bg-accent text-white' : 'text-brand-grey hover:text-brand-black dark:hover:text-slate-50 hover:bg-gray-100 dark:hover:bg-slate-800'}`}>
              {label} <span className={`rounded-full px-2 text-xs leading-5 ${tab === id ? 'bg-white text-gray-900' : 'bg-gray-200 dark:bg-slate-700 text-gray-800 dark:text-slate-100'}`}>{n}</span>
            </button>
          ))}
        </div>
        <ListFilter filter={filter} />
        <SelectionBar selection={selection}>
          <Button size="sm" variant="danger" onClick={() => page.exclude(visible.filter((r) => selection.picked.includes(r.employee)))}>Exclude {people(selection.picked.length)}</Button>
        </SelectionBar>
        <PayrollTable label="Payroll review" columns={columns} rows={visible} selection={selection.ids.size ? selection : null}
          empty={filter.query || filter.department ? 'No employee matches the search.' : 'No employees here.'}
          renderExpanded={(r) => expanded === (r.key || r.employee) && r.salary_slip && <SlipCalculation slip={r.salary_slip} payroll={payroll} onViewLoan={page.can.view_loans ? page.viewLoan : undefined} />} />
      </div>

      {payroll.runs?.length > 0 && (
        <div data-testid="payroll-runs" className="glass-panel rounded-2xl border p-5 space-y-2 text-sm">
          <h4 className="font-bold text-brand-grey">Payroll runs</h4>
          <ul className="divide-y divide-gray-200 dark:divide-slate-700">
            {payroll.runs.map((run) => (
              <li key={run.name} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span className="text-brand-black dark:text-slate-50"><strong>{run.name}</strong> · {run.run_type} · {run.draft_count || 0} draft, {run.submitted_count || 0} submitted</span>
                <Badge variant={STATUS_VARIANT[run.status]}>{run.status_label}</Badge>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
