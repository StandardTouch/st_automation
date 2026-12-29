import React, { useState } from 'react';
import { Modal } from '../../components/common/Modal';
import { Button } from '../../components/common/Button';
import { Figures, people } from './PayrollTable';
import { money } from './money';

const suggestionFor = (row) => (row.category !== 'held' ? '' : row.loan_repayment > 0 ? 'Loan repayment issue' : 'Negative net pay');

// Excludes one or several employees. `onConfirm(reason, remarks)` rejects with the answer of the server.
export function ExclusionDialog({ rows, company, periodLabel, payroll, reasons, onConfirm, onClose }) {
  const [reason, setReason] = useState('');
  const [remarks, setRemarks] = useState('');
  const [problem, setProblem] = useState('');
  const [saving, setSaving] = useState(false);
  const single = rows.length === 1 ? rows[0] : null;
  const amount = (v) => (v == null ? 'Not calculated yet' : money(v, payroll || undefined));
  const suggestion = single && suggestionFor(single);
  const drafts = rows.filter((r) => r.salary_slip).length;
  const runs = [...new Set(rows.map((r) => r.payroll_entry).filter(Boolean))];

  const confirm = async (event) => {
    event.preventDefault();
    if (saving) return;
    if (!reason) { setProblem('Choose a reason.'); return; }
    if (reason === 'Other' && !remarks.trim()) { setProblem('Write remarks when the reason is Other.'); return; }
    setProblem('');
    setSaving(true);
    try {
      await onConfirm(reason, remarks.trim());
    } catch (err) {
      setProblem(err.message || 'The employee could not be excluded. Nothing was changed.');
      setSaving(false);
    }
  };

  const input = 'w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-600 rounded-xl px-3 py-2 text-sm text-brand-black dark:text-slate-50';
  return (
    <Modal isOpen onClose={saving ? () => {} : onClose} title={single ? `Exclude ${single.employee_name}` : `Exclude ${people(rows.length)}`} subtitle={`${company} · ${periodLabel}${runs.length ? ` · ${runs.join(', ')}` : ''}`}>
      <form onSubmit={confirm} className="space-y-5 text-sm" data-testid="exclusion-dialog" noValidate>
        {single ? (
          <Figures columns="grid-cols-2" items={[
            ['Employee ID', single.employee], ['Gross earnings', amount(single.gross_pay)],
            ['Regular deductions', amount(single.regular_deduction)], ['Loan repayment', amount(single.loan_repayment)],
            ['Net pay', amount(single.net_pay), single.net_pay < 0 ? 'text-rose-700' : undefined],
          ]} />
        ) : (
          <ul aria-label="Affected employees" className="max-h-52 overflow-y-auto divide-y divide-gray-200 dark:divide-slate-700 rounded-xl border border-gray-200 dark:border-slate-700">
            {rows.map((r) => (
              <li key={r.employee} className="flex flex-wrap justify-between gap-x-4 px-4 py-2">
                <span className="text-brand-black dark:text-slate-50"><strong>{r.employee_name}</strong> ({r.employee})</span>
                <span className="text-gray-700 dark:text-slate-200">{r.net_pay == null ? amount(null) : `Gross ${amount(r.gross_pay)}, loan ${amount(r.loan_repayment)}, net ${amount(r.net_pay)}`}</span>
              </li>
            ))}
          </ul>
        )}

        <div className="space-y-1">
          <label htmlFor="exclusion-reason" className="font-semibold text-brand-black dark:text-slate-50">Reason</label>
          <select id="exclusion-reason" value={reason} onChange={(e) => setReason(e.target.value)} aria-required="true" className={input}>
            <option value="">Choose a reason</option>
            {reasons.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
          {suggestion && reason !== suggestion && (
            <p className="text-gray-700 dark:text-slate-200">Net pay is negative. <button type="button" className="underline font-semibold py-1" onClick={() => setReason(suggestion)}>Use “{suggestion}”</button></p>
          )}
        </div>
        <div className="space-y-1">
          <label htmlFor="exclusion-remarks" className="font-semibold text-brand-black dark:text-slate-50">Remarks{reason === 'Other' ? '' : ' (optional)'}</label>
          <textarea id="exclusion-remarks" rows={3} value={remarks} onChange={(e) => setRemarks(e.target.value)} className={input} />
        </div>

        <div className="space-y-2 rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-900/60 p-4 text-gray-700 dark:text-slate-200">
          <p>{single
            ? 'This employee will be excluded from the selected payroll. Their employment, salary structure and loan records will remain unchanged. Their salary can be processed later through supplementary payroll.'
            : 'These employees will be excluded from the selected payroll. Their employment, salary structure and loan records will remain unchanged. Their salaries can be processed later through supplementary payroll.'}</p>
          {drafts > 0 && <p>{single ? `Draft salary slip ${single.salary_slip}` : `${drafts} draft salary slip${drafts === 1 ? '' : 's'}`} will be cancelled and kept as a record, not deleted. A cancelled salary slip can no longer be submitted.</p>}
        </div>
        {problem && <p role="alert" className="rounded-xl border border-rose-300 bg-rose-50 p-3 text-rose-800">{problem}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose} disabled={saving}>Cancel</Button>
          <Button type="submit" variant="danger-solid" isLoading={saving}>Confirm Exclusion</Button>
        </div>
      </form>
    </Modal>
  );
}
