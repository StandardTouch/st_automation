import React, { useEffect, useRef, useState } from 'react';
import { AlertCircle, ArrowLeft, CheckCircle2, ExternalLink } from 'lucide-react';
import { Badge } from '../../components/common/Badge';
import { Button } from '../../components/common/Button';
import { Modal } from '../../components/common/Modal';
import { formatDate, formatDateTime } from '../../api/client';
import { payrollApi } from '../../api/payrollApi';
import { useLoaded, Loading } from './PayrollDialogs';
import { Figures, linkButton, people } from './PayrollTable';
import { money } from './money';

export const submitLabel = (run, n) => `Submit ${run.run_type === 'Supplementary' ? 'Supplementary ' : ''}Payroll for ${people(n)}`;

const box = 'rounded-xl border border-gray-200 dark:border-slate-700';
const danger = 'rounded-xl border border-rose-300 bg-rose-50 p-3 text-rose-800';
const warning = 'rounded-xl border border-amber-300 bg-amber-50 p-3 text-amber-900';

const DeskLink = ({ doctype, name, children }) => (
  <a href={`/app/${doctype.toLowerCase().replace(/ /g, '-')}/${encodeURIComponent(name)}`} target="_blank" rel="noreferrer" className={`${linkButton} inline-flex items-center gap-1`}>
    {children || name}<ExternalLink className="h-3.5 w-3.5" aria-hidden="true" /><span className="sr-only">(opens in a new tab)</span>
  </a>
);

const cell = 'px-3 py-2 text-right whitespace-nowrap';

function Ledger({ caption, lines, format }) {
  const sum = (f) => lines.reduce((t, l) => t + l[f], 0);
  return (
    <div role="region" aria-label={caption} tabIndex={0} className={`overflow-x-auto ${box}`}>
      <table className="w-full text-left text-sm">
        <caption className="px-3 pt-3 text-left font-bold text-brand-black dark:text-slate-50">{caption}</caption>
        <thead><tr className="text-brand-grey"><th className="px-3 py-2">Account</th><th className={cell}>Debit</th><th className={cell}>Credit</th></tr></thead>
        <tbody className="divide-y divide-gray-200 dark:divide-slate-700">
          {lines.map((l) => (
            <tr key={l.account}><td className="px-3 py-2">{l.account}</td><td className={cell}>{l.debit ? format(l.debit) : ''}</td><td className={cell}>{l.credit ? format(l.credit) : ''}</td></tr>
          ))}
        </tbody>
        <tfoot><tr className="border-t border-gray-300 dark:border-slate-600 font-bold text-brand-black dark:text-slate-50"><td className="px-3 py-2">Total</td><td className={cell}>{format(sum('debit'))}</td><td className={cell}>{format(sum('credit'))}</td></tr></tfoot>
      </table>
    </div>
  );
}

export function ChangedAmounts({ changes, format }) {
  return (
    <div role="region" aria-label="Changed amounts" tabIndex={0} data-testid="changed-amounts" className={`overflow-x-auto ${box} bg-white dark:bg-slate-900`}>
      <table className="w-full text-left text-sm text-gray-700 dark:text-slate-200">
        <thead><tr className="text-brand-grey"><th className="px-3 py-2">Employee</th><th className={cell}>Reviewed net pay</th><th className={cell}>Net pay now</th><th className={cell}>Difference</th><th className="px-3 py-2">Reason</th></tr></thead>
        <tbody className="divide-y divide-gray-200 dark:divide-slate-700">
          {changes.map((c) => (
            <tr key={c.salary_slip}>
              <td className="px-3 py-2 font-bold">{c.employee_name}</td><td className={cell}>{format(c.before)}</td>
              <td className={cell}>{c.now == null ? '–' : format(c.now)}</td><td className={cell}>{c.difference == null ? '–' : format(c.difference)}</td><td className="px-3 py-2 min-w-48">{c.reason}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const Employees = ({ title, rows, render }) => rows.length > 0 && (
  <details className={box}>
    <summary className="cursor-pointer px-4 py-3 font-bold text-brand-black dark:text-slate-50">{title}</summary>
    <ul className="max-h-60 overflow-y-auto divide-y divide-gray-200 dark:divide-slate-700 border-t border-gray-200 dark:border-slate-700">
      {rows.map((r) => <li key={r.employee} className="flex flex-wrap justify-between gap-x-4 px-4 py-2"><span><strong>{r.employee_name}</strong> ({r.employee})</span><span>{render(r)}</span></li>)}
    </ul>
  </details>
);

// The last step before salary slips are final. Every figure comes from the server, which checks all of
// it again. `onSubmit(snapshot)` rejects with the answer of the server.
export function SubmitDialog({ run, periodLabel, onSubmit, onRecalculate, onReview, onClose }) {
  const [attempt, setAttempt] = useState(0);
  const { data: c, error } = useLoaded(() => payrollApi.getConfirmation(run.payroll_entry), [run.payroll_entry, attempt]);
  const [reviewed, setReviewed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');
  const sent = useRef(false); // a second click must not send a second request
  const format = (v) => money(v, c || undefined);

  const act = async (action) => {
    if (sent.current) return;
    sent.current = true;
    setSaving(true);
    setProblem('');
    try {
      await action();
    } catch (err) {
      setProblem(err.message || 'The server did not answer. Check the submission history before you try again.');
      setReviewed(false);
      setAttempt((n) => n + 1);
    } finally {
      sent.current = false;
      setSaving(false);
    }
  };

  const t = c?.totals;
  return (
    <Modal isOpen onClose={saving ? () => {} : onClose} maxWidth="max-w-4xl" title={`Submit ${run.run_type === 'Supplementary' ? 'Supplementary ' : ''}Payroll`} subtitle={`${periodLabel} · ${run.payroll_entry}`}>
      <div data-testid="submit-dialog" className="space-y-5 text-sm text-gray-700 dark:text-slate-200">
        {problem && <p role="alert" className={danger}>{problem}</p>}
        {!c && (error ? <Loading error={error} /> : <p role="status" className="text-brand-grey">Checking salaries, loans and accounts…</p>)}
        {c?.blockers.length > 0 && (
          <div role="alert" data-testid="submission-blockers" className={`${danger} space-y-2`}>
            <p className="font-bold">This payroll cannot be submitted yet.</p>
            <ul className="list-disc space-y-2 pl-5">
              {c.blockers.map((b, i) => <li key={i}>{b.message} {b.document_name && <DeskLink doctype={b.document_type} name={b.document_name}>Open {b.document_type} {b.document_name}</DeskLink>}</li>)}
            </ul>
          </div>
        )}
        {c?.changes.length > 0 && (
          <div className="space-y-3">
            <p role="alert" className={warning}>The records behind {people(c.changes.length).toLowerCase()} changed after the review, so the reviewed amounts are no longer correct. Recalculate the drafts and review them again.</p>
            <ChangedAmounts changes={c.changes} format={format} />
          </div>
        )}
        {c && (
          <>
            <Figures columns="grid-cols-1 sm:grid-cols-2 lg:grid-cols-3" items={[
              ['Company', c.company], ['Payroll period', `${formatDate(c.start_date)} – ${formatDate(c.end_date)}`], ['Payroll entry', c.payroll_entry],
              ['Payroll type', c.run_type], ['Posting date', formatDate(c.posting_date)], ['Currency', c.currency],
            ]} />
            <Figures columns="grid-cols-2 lg:grid-cols-4" items={[
              ['Employees to submit', t.employee_count, 'text-emerald-700'], ['Employees excluded', c.counts.excluded], ['Already submitted', c.counts.submitted], ['Employees pending', c.counts.pending],
              ...(c.counts.missing_structure ? [['Without salary structure', c.counts.missing_structure]] : []),
            ]} />
            <Figures columns="grid-cols-1 sm:grid-cols-2 lg:grid-cols-4" items={[
              ['Gross earnings', format(t.gross_pay)], ['Regular deductions', format(t.deductions)], ['Loan principal', format(t.loan_principal)], ['Loan interest', format(t.loan_interest)],
              ...(t.loan_other ? [['Other loan deductions', format(t.loan_other)]] : []), ['Total loan repayments', format(t.loan_repayment)],
              ['Employer contributions', format(t.employer_contribution)], ['Net salary payable', format(t.net_pay), 'text-emerald-700'],
              ...(t.rounded_payable != null ? [['Rounded payable', format(t.rounded_payable)]] : []),
            ]} />
          </>
        )}
        {c?.accounting && (
          <section aria-label="Accounting preview" data-testid="accounting-preview" className="space-y-3">
            <h4 className="font-bold text-brand-black dark:text-slate-50">Accounting preview</h4>
            <Ledger caption="Salary accrual" lines={c.accounting.accrual} format={format} />
            {c.accounting.loans.length > 0 && <Ledger caption="Loan repayments" lines={c.accounting.loans} format={format} />}
            {c.accounting.loans.length > 0 && <p>Lending also books interest and instalments of these loans that fall due by the period end and are not posted yet. The result lists them. Lending dates repayments in the ledger on the day of submission, the salary accrual has the posting date. If they are in different months, Payroll Payable shows the loan repayments as open at the end of the first one.</p>}
          </section>
        )}
        {c && (
          <>
            <Employees title={`Employees to submit (${c.employees.length})`} rows={c.employees} render={(r) => `Gross ${format(r.gross_pay)}, deductions ${format(r.deductions)}, loan ${format(r.loan_repayment)}, net ${format(r.net_pay)}${r.withheld ? '. Withheld: booked, but left out of the normal salary payment' : ''}`} />
            <Employees title={`Employees not paid in this payroll (${c.excluded.length})`} rows={c.excluded} render={(r) => r.reason} />
          </>
        )}
        {c?.can_submit && (
          <>
            {!c.recalculated && <p>This is a large payroll. Every salary is calculated again when the submission starts. If an amount changed, nothing is submitted.</p>}
            <p className={warning}>Official submission will submit salary slips and create the required payroll accounting entries. Salary payment is a separate action.</p>
            <label className={`flex items-start gap-2 cursor-pointer p-3 ${box}`}>
              <input type="checkbox" checked={reviewed} disabled={saving} onChange={(e) => setReviewed(e.target.checked)} className="mt-1" />
              <span>I have reviewed the selected employees, deductions and net payable amount for this payroll.</span>
            </label>
          </>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          {c?.changes.length > 0 ? (
            <>
              <Button variant="ghost" disabled={saving} onClick={onClose}>Return to Payroll Review</Button>
              <Button variant="secondary" disabled={saving} onClick={() => onReview(c.changes[0].employee)}>Review Changes</Button>
              <Button variant="primary" isLoading={saving} onClick={() => act(async () => { await onRecalculate(c.changes.map((x) => x.employee)); setAttempt((n) => n + 1); })}>Recalculate Drafts</Button>
            </>
          ) : (
            <>
              <Button variant="ghost" disabled={saving} onClick={onClose}>Cancel</Button>
              {c?.can_submit && <Button variant="primary" icon={CheckCircle2} disabled={!reviewed} isLoading={saving} onClick={() => act(() => onSubmit(c.snapshot))}>Confirm Official Submission</Button>}
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}

const OUTCOME = { Completed: 'success', Failed: 'danger', Cancelled: 'default', Queued: 'info', Processing: 'info' };

export function SubmissionHistoryDialog({ submissions, payroll, onOpen, onClose }) {
  const format = (v) => money(v, payroll || undefined);
  return (
    <Modal isOpen onClose={onClose} closeOnBackdrop maxWidth="max-w-3xl" title="Submission History">
      <ol data-testid="submission-history" className="divide-y divide-gray-200 dark:divide-slate-700 text-sm text-gray-700 dark:text-slate-200">
        {submissions.length === 0 && <li className="text-brand-grey">This payroll was not submitted yet.</li>}
        {submissions.map((s) => (
          <li key={s.name} className="space-y-1 py-3">
            <p className="flex flex-wrap items-center gap-2"><strong>{s.name}</strong> · {s.payroll_entry} · {s.run_type} <Badge variant={OUTCOME[s.status]}>{s.status}</Badge></p>
            <p className="text-brand-grey">Confirmed {formatDateTime(s.confirmed_on)} by {s.confirmed_by}{s.completed_on ? `, ended ${formatDateTime(s.completed_on)}` : ''}{s.retry_of ? `, repeats ${s.retry_of}` : ''}</p>
            <p>{people(s.employee_count)}, gross {format(s.gross_pay)}, loan repayments {format(s.loan_repayment)}, net {format(s.net_pay)}</p>
            {s.error && <p className="text-rose-700">{s.error}</p>}
            {s.changes.length > 0 && <ChangedAmounts changes={s.changes} format={format} />}
            {s.status === 'Completed' && <button type="button" className={linkButton} onClick={() => onOpen(s.name)}>View Result</button>}
          </li>
        ))}
      </ol>
    </Modal>
  );
}

function Payslips({ payslips: p, onRetry }) {
  const [busy, setBusy] = useState(false);
  if (!p.enabled) return <p>Payslip emails are switched off in Payroll Settings.</p>;
  const parts = [[p.sent, 'sent'], [p.queued, 'waiting to be sent'], [p.waiting, p.lost ? 'not sent because the background job stopped' : 'being prepared'], [p.failed, 'failed'], [p.unclear, 'with an unclear result'], [p.no_address, 'without an email address']].filter(([n]) => n);
  return (
    <div className="space-y-2">
      <p>Payslip emails: {parts.map(([n, text]) => `${n} ${text}`).join(', ') || 'none'}.</p>
      {p.problems.length > 0 && (
        <div role="alert" className={`${warning} space-y-2`}>
          <p>The payroll is submitted and correct. Only these payslip emails need attention:</p>
          <ul className="list-disc pl-5">{p.problems.map((x) => <li key={x.employee_name}>{x.employee_name}: {x.reason}</li>)}</ul>
        </div>
      )}
      {p.can_retry && <Button size="sm" variant="secondary" isLoading={busy} onClick={async () => { setBusy(true); try { await onRetry(); } finally { setBusy(false); } }}>Send Missing Payslips</Button>}
    </div>
  );
}

const Documents = ({ title, doctype, rows, canOpen, format }) => (
  <details className={box}>
    <summary className="cursor-pointer px-4 py-3 font-bold text-brand-black dark:text-slate-50">{title} ({rows.length})</summary>
    <ul className="max-h-60 overflow-y-auto divide-y divide-gray-200 dark:divide-slate-700 border-t border-gray-200 dark:border-slate-700">
      {rows.map((d) => (
        <li key={d.name} className="flex flex-wrap justify-between gap-x-4 px-4 py-2">
          <span>{canOpen ? <DeskLink doctype={doctype} name={d.name} /> : d.name} · {d.purpose}{d.loan ? ` for loan ${d.loan}` : ''}</span><span>{format(d.amount)}</span>
        </li>
      ))}
    </ul>
  </details>
);

export function SubmissionResult({ submission: s, page, pending, onViewSlips, onViewExcluded, onPending, onHistory, onOverview, onNotify }) {
  const [attempt, setAttempt] = useState(0);
  const { data: d, error } = useLoaded(() => payrollApi.getSubmission(s.name), [s.name, attempt]);
  const format = (v) => money(v, page.payroll || undefined);
  const heading = useRef(null);
  useEffect(() => { heading.current?.focus(); }, []);
  const retry = async () => {
    try {
      onNotify((await payrollApi.retryPayslips(s.name)).message, 'success');
    } catch (err) {
      onNotify(err.message, 'error');
    }
    setAttempt((n) => n + 1);
  };
  return (
    <div data-testid="submission-result" className="glass-panel rounded-3xl p-6 sm:p-8 border space-y-6 max-w-5xl mx-auto text-sm text-gray-700 dark:text-slate-200">
      <div className="flex items-start gap-3">
        <CheckCircle2 className="h-8 w-8 shrink-0 text-emerald-600" aria-hidden="true" />
        <div>
          <h3 ref={heading} tabIndex={-1} className="text-xl font-heading font-bold text-brand-black dark:text-slate-50 focus:outline-none">{s.run_type === 'Supplementary' ? 'Supplementary Payroll' : 'Payroll'} Submitted Successfully</h3>
          <p className="text-brand-grey">{page.company} · {page.periodLabel} · {s.payroll_entry}</p>
          <p className="text-brand-grey">Submitted {formatDateTime(s.completed_on)} by {s.confirmed_by}</p>
        </div>
      </div>
      <Figures columns="grid-cols-1 sm:grid-cols-2 lg:grid-cols-4" items={[
        ['Employees submitted', s.submitted_count, 'text-emerald-700'], ['Employees excluded', s.excluded_count], ['Gross earnings', format(s.gross_pay)], ['Regular deductions', format(s.deductions)],
        ['Loan repayments', format(s.loan_repayment)], ['Employer contributions', format(s.employer_contribution)], ['Net salary payable', format(s.net_pay), 'text-emerald-700'], ['Accounting status', 'Posted and verified'],
      ]} />
      <p>The salaries are payable now. No salary payment was made. Payment is a separate action.</p>
      {!d ? <Loading error={error} /> : (
        <>
          {d.payslips && <Payslips payslips={d.payslips} onRetry={retry} />}
          {d.ledger.map((l) => <Ledger key={l.voucher_type} caption={l.voucher_type === 'Journal Entry' ? 'Salary accrual' : 'Loan repayments'} lines={l.lines} format={format} />)}
          {d.documents['Journal Entry'] && <Documents title="Accounting Entries" doctype="Journal Entry" rows={d.documents['Journal Entry']} canOpen={d.can_open['Journal Entry']} format={format} />}
          {d.documents['Loan Repayment'] && <Documents title="Loan Repayments" doctype="Loan Repayment" rows={d.documents['Loan Repayment']} canOpen={d.can_open['Loan Repayment']} format={format} />}
          {Object.entries(d.loan_documents || {}).filter(([, names]) => names.length).map(([doctype, names]) => (
            <details key={doctype} className={box}>
              <summary className="cursor-pointer px-4 py-3 font-bold text-brand-black dark:text-slate-50">{doctype} raised with this payroll ({names.length})</summary>
              <p className="border-t border-gray-200 dark:border-slate-700 px-4 py-2 max-h-60 overflow-y-auto">{names.join(', ')}</p>
            </details>
          ))}
        </>
      )}
      <div className="flex flex-wrap gap-2 border-t border-gray-200 dark:border-slate-700 pt-4">
        <Button variant="primary" onClick={onViewSlips}>View Submitted Salary Slips</Button>
        {pending > 0 && page.can.prepare_supplementary && <Button variant="secondary" onClick={onPending}>Process Pending Employees</Button>}
        {s.excluded_count > 0 && <Button variant="secondary" onClick={onViewExcluded}>View Excluded Employees</Button>}
        <Button variant="secondary" onClick={onHistory}>View Submission History</Button>
        {d?.can_open['Payroll Entry'] && <span className="self-center"><DeskLink doctype="Payroll Entry" name={s.payroll_entry}>View Payroll Entry</DeskLink></span>}
        <Button variant="ghost" icon={ArrowLeft} onClick={onOverview}>Return to Payroll Overview</Button>
      </div>
    </div>
  );
}

// Shown above the review until the drafts were corrected or submitted.
export function FailedAttempt({ submission: s, payroll, onRecalculate, busy }) {
  return (
    <div role="alert" data-testid="failed-submission" className={`${danger} space-y-3 text-sm`}>
      <p className="flex items-start gap-2 font-bold"><AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />The submission of {formatDateTime(s.completed_on || s.confirmed_on)} failed. No salary slip, loan repayment or accounting entry was saved.</p>
      <p>{s.error}</p>
      {s.changes.length > 0 && (
        <>
          <ChangedAmounts changes={s.changes} format={(v) => money(v, payroll)} />
          {onRecalculate && <Button size="sm" variant="secondary" isLoading={busy} onClick={() => onRecalculate(s.changes.map((c) => c.employee))}>Recalculate Drafts</Button>}
        </>
      )}
    </div>
  );
}
