import React, { useEffect, useRef, useState } from 'react';
import { PlayCircle } from 'lucide-react';
import { Badge } from '../../components/common/Badge';
import { Button } from '../../components/common/Button';
import { Modal } from '../../components/common/Modal';
import { formatDate } from '../../api/client';
import { payrollApi } from '../../api/payrollApi';
import { Calculation } from './PayrollDialogs';
import { EmployeeName, ListFilter, PayrollTable, SelectionBar, linkButton, people, useListFilter, useSelection } from './PayrollTable';
import { money } from './money';

// Employees of the period who still have to be paid, and the way to a supplementary payroll.
export function PendingEmployees({ rows, page, onGenerate }) {
  const { payroll, company, startDate, endDate, snapshot } = page;
  const [amounts, setAmounts] = useState({}); // calculated on request, never saved
  const [calculating, setCalculating] = useState('');
  const [open, setOpen] = useState('');
  const [confirming, setConfirming] = useState(false);
  const current = useRef(snapshot);
  current.current = snapshot;
  useEffect(() => { setAmounts({}); setOpen(''); setConfirming(false); }, [snapshot]);
  const { visible, filter } = useListFilter(rows);
  const selection = useSelection(visible.filter((r) => r.can_select && page.can.prepare_supplementary).map((r) => r.employee));
  if (!rows.length) return null;
  const chosen = visible.filter((r) => selection.picked.includes(r.employee));
  const known = chosen.filter((r) => amounts[r.employee]?.net_pay != null);
  const total = known.reduce((sum, r) => sum + amounts[r.employee].net_pay, 0);

  // One after the other: a calculation holds the payroll lock of the company.
  const calculate = async (employees) => {
    for (const employee of employees) {
      setCalculating(employee);
      let result;
      try {
        result = (await payrollApi.calculatePendingEmployee(company, startDate, endDate, employee)).data;
      } catch (err) {
        result = { error: err.message || 'Could not be calculated' };
      }
      if (current.current !== snapshot) break; // the period changed meanwhile
      setAmounts((a) => ({ ...a, [employee]: result }));
    }
    setCalculating('');
  };

  const amountOf = (r) => {
    const a = amounts[r.employee];
    if (calculating === r.employee) return 'Calculating…';
    if (!a) return <span className="text-brand-grey">Not calculated</span>;
    if (a.error) return <span className="text-rose-700">{a.error}</span>;
    return <span className={`font-bold ${a.net_pay < 0 ? 'text-rose-700' : ''}`}>{money(a.net_pay, payroll)}</span>;
  };

  const columns = [
    { label: 'Employee', render: (r) => <EmployeeName row={r} /> },
    { label: 'Original payroll', render: (r) => r.original_entry || '–' },
    { label: 'Reason', render: (r) => <span className="block max-w-56">{r.reason}</span> },
    { label: 'Excluded on', render: (r) => (r.excluded_on ? formatDate(r.excluded_on) : '–') },
    { label: 'Eligibility', render: (r) => <span className="block max-w-56">{r.eligibility}</span> },
    { label: 'Net pay now', right: true, render: amountOf },
    { label: 'Resolution', render: (r) => <Badge variant={r.resolution === 'Excluded' ? 'warning' : 'default'}>{r.resolution}</Badge> },
    { label: 'Action', render: (r) => (
      <div className="flex flex-wrap justify-end md:justify-start gap-x-3">
        {page.can.prepare_supplementary && r.can_select && <button type="button" className={linkButton} disabled={!!calculating} aria-label={`Calculate ${r.employee_name}`} onClick={() => { setOpen(r.employee); calculate([r.employee]); }}>Recalculate</button>}
        {page.canReinclude(r) && <button type="button" className={linkButton} disabled={page.busy} aria-label={`Re-include pending ${r.employee_name}`} onClick={() => page.reinclude(r)}>Re-include</button>}
        {page.can.view_exclusions && <button type="button" className={linkButton} aria-label={`History of pending ${r.employee_name}`} onClick={() => page.viewHistory(r)}>History</button>}
      </div>
    ) },
  ];

  return (
    <section aria-label="Pending employees" data-testid="pending-employees" className="glass-panel rounded-2xl border p-5 space-y-4">
      <div>
        <h3 className="text-lg font-bold text-brand-black dark:text-slate-50">Pending Employees ({rows.length})</h3>
        <p className="text-sm text-brand-grey">
          {payroll?.main_completed
            ? 'The main payroll is completed. Select the employees to pay in a supplementary payroll.'
            : 'These employees are not paid in the current payroll. A supplementary payroll is possible after the main payroll is officially completed.'}
        </p>
      </div>
      {rows.length > 8 && <ListFilter filter={filter} />}
      <SelectionBar selection={selection}>
        <Button size="sm" variant="secondary" disabled={!!calculating} onClick={() => calculate(selection.picked)}>{calculating ? 'Calculating…' : 'Review Selected'}</Button>
        <Button size="sm" variant="primary" icon={PlayCircle} disabled={!!calculating || page.busy} onClick={() => setConfirming(true)}>Generate Supplementary Payroll for {people(chosen.length)}</Button>
        {known.length > 0 && <span className="text-gray-700 dark:text-slate-200">Net pay of {known.length} calculated: <strong>{money(total, payroll)}</strong></span>}
      </SelectionBar>
      <PayrollTable label="Pending employees" columns={columns} rows={visible} selection={selection.ids.size ? selection : null}
        renderExpanded={(r) => open === r.employee && amounts[r.employee]?.net_pay != null && <Calculation data={amounts[r.employee]} payroll={payroll} onViewLoan={page.can.view_loans ? page.viewLoan : undefined} />} />
      {confirming && (
        <Modal isOpen onClose={() => setConfirming(false)} title="Generate Supplementary Payroll" subtitle={`${company} · ${page.periodLabel} · linked to ${payroll.main_entry}`}>
          <div className="space-y-4 text-sm text-gray-700 dark:text-slate-200">
            <ul className="max-h-60 overflow-y-auto divide-y divide-gray-200 dark:divide-slate-700 rounded-xl border border-gray-200 dark:border-slate-700">
              {chosen.map((r) => <li key={r.employee} className="flex flex-wrap justify-between gap-x-4 px-4 py-2"><span><strong>{r.employee_name}</strong> ({r.employee})</span><span>{amountOf(r)}</span></li>)}
            </ul>
            <p>Draft salary slips are made for these employees only. The original payroll does not change. Each employee stays pending until the supplementary payroll is officially submitted.</p>
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setConfirming(false)}>Cancel</Button>
              <Button variant="primary" onClick={() => { setConfirming(false); onGenerate(selection.picked); }}>Generate Drafts for {people(chosen.length)}</Button>
            </div>
          </div>
        </Modal>
      )}
    </section>
  );
}
