import React, { useEffect, useState } from 'react';
import { Modal } from '../../components/common/Modal';
import { callApi, formatDateTime } from '../../api/client';
import { payrollApi } from '../../api/payrollApi';
import { money } from './money';

export function useLoaded(request, deps) {
  const [state, setState] = useState({ data: null, error: '' });
  useEffect(() => {
    let live = true;
    setState({ data: null, error: '' });
    request().then((r) => live && setState({ data: r.data, error: '' })).catch((e) => live && setState({ data: null, error: e.message || 'Could not load' }));
    return () => { live = false; };
  }, deps);
  return state;
}

export const Loading = ({ error }) => (error
  ? <p role="alert" className="rounded-xl border border-rose-300 bg-rose-50 p-3 text-sm text-rose-800">{error}</p>
  : <p className="text-sm text-brand-grey">Loading…</p>);

export function SlipPreviewDialog({ slip, onClose }) {
  const { data, error } = useLoaded(() => callApi('st_automation.api.payroll.get_salary_slip_print_html', { salary_slip: slip.salary_slip }), [slip.salary_slip]);
  return (
    <Modal isOpen onClose={onClose} closeOnBackdrop title={`Salary Slip: ${slip.employee_name}`} subtitle={slip.salary_slip} maxWidth="max-w-4xl">
      {data ? <iframe srcDoc={data.html} title="Salary slip" sandbox="" className="h-[60vh] w-full rounded-xl border border-gray-200 dark:border-slate-700 bg-white" /> : <Loading error={error} />}
    </Modal>
  );
}

export function HistoryDialog({ row, company, startDate, endDate, payroll, onClose }) {
  const { data, error } = useLoaded(() => payrollApi.getExclusionHistory(company, startDate, endDate, row.employee), [row.employee]);
  return (
    <Modal isOpen onClose={onClose} closeOnBackdrop title={`Exclusion History: ${row.employee_name}`} subtitle={`${row.employee} · ${startDate} to ${endDate}`}>
      {!data ? <Loading error={error} /> : (
        <ol data-testid="exclusion-history" className="space-y-4 border-l-2 border-gray-200 dark:border-slate-700 pl-5 text-sm">
          {data.length === 0 && <li className="text-brand-grey">Nothing recorded for this period.</li>}
          {data.map((e, i) => (
            <li key={i} className="space-y-0.5 text-gray-700 dark:text-slate-200">
              <p className="font-bold text-brand-black dark:text-slate-50">{e.event}{e.reason ? `: ${e.reason}` : ''}</p>
              <p className="text-brand-grey">{formatDateTime(e.on)} by {e.by}</p>
              {e.remarks && <p className="whitespace-pre-line">{e.remarks}</p>}
              {e.salary_slip && <p>{e.salary_slip}{e.net_pay != null ? `, net ${money(e.net_pay, payroll || undefined)}` : ''}</p>}
            </li>
          ))}
        </ol>
      )}
    </Modal>
  );
}

const Lines = ({ title, lines, total, format }) => (
  <div>
    <h5 className="font-bold text-brand-black dark:text-slate-50">{title}</h5>
    <ul className="mt-1 space-y-1">
      {lines.length === 0 && <li className="text-brand-grey">None</li>}
      {lines.map((l, i) => <li key={i} className="flex justify-between gap-4"><span className="min-w-0 break-words">{l.label}</span><span className="whitespace-nowrap">{format(l.amount)}</span></li>)}
      <li className="flex justify-between gap-4 border-t border-gray-300 dark:border-slate-600 pt-1 font-bold text-brand-black dark:text-slate-50"><span>Total</span><span>{format(total)}</span></li>
    </ul>
  </div>
);

export function Calculation({ data: c, payroll, onViewLoan }) {
  const format = (v) => money(v, payroll || undefined);
  const loans = c.loans.map((l) => ({
    label: l.loan && onViewLoan ? <button type="button" className="text-left underline underline-offset-2 hover:text-brand-black dark:hover:text-white" onClick={() => onViewLoan(l.loan)}>View Loan {l.loan}</button> : l.loan || 'Loan',
    amount: l.total,
  }));
  return (
    <div data-testid="salary-calculation" className="space-y-4 rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-900/60 p-4 text-sm text-left text-gray-700 dark:text-slate-200">
      {c.net_pay < 0 && (
        <p className="rounded-xl border border-rose-300 bg-rose-50 p-3 text-rose-800">
          Deductions and loan repayments are {format(-c.net_pay)} more than the earnings. This salary slip is held and cannot be submitted until the loan, attendance or salary structure is corrected.
        </p>
      )}
      <div className="grid gap-5 lg:grid-cols-3">
        <Lines title="Earnings" lines={c.earnings} total={c.gross_pay} format={format} />
        <Lines title="Regular deductions" lines={c.deductions} total={c.regular_deduction} format={format} />
        <Lines title="Loan repayments" lines={loans} total={c.loan_repayment} format={format} />
      </div>
      <p>Paid days: {c.payment_days} of {c.total_working_days}{c.absent_days ? `, absent ${c.absent_days}` : ''}{c.leave_without_pay ? `, unpaid leave ${c.leave_without_pay}` : ''}</p>
      <p className="font-bold text-brand-black dark:text-slate-50">
        {format(c.gross_pay)} − {format(c.regular_deduction)} − {format(c.loan_repayment)} = <span className={c.net_pay < 0 ? 'text-rose-700' : 'text-emerald-700'}>{format(c.net_pay)}</span> net pay
      </p>
    </div>
  );
}

export function SlipCalculation({ slip, ...rest }) {
  const { data, error } = useLoaded(() => payrollApi.getSalaryCalculation(slip), [slip]);
  return data ? <Calculation data={data} {...rest} /> : <Loading error={error} />;
}
