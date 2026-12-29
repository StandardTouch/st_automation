import React, { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { Badge } from '../../components/common/Badge';
import { Button } from '../../components/common/Button';
import { CATEGORY, EmployeeName, Figures, ListFilter, PayrollTable, SelectionBar, linkButton, people, useListFilter, useSelection } from './PayrollTable';

const LABELS = { ...CATEGORY, not_prepared: ['Included', 'success'], ready: ['Draft exists', 'info'], held: ['Draft held', 'danger'], failed: ['Calculation failed', 'danger'] };

// Who will get a salary slip, before the drafts are made.
export function EmployeeSelection({ review, page }) {
  const [open, setOpen] = useState(false);
  const { visible, filter } = useListFilter(review.rows);
  const selection = useSelection(visible.filter((r) => r.category === 'not_prepared' && page.canExclude(r)).map((r) => r.employee));
  const c = review.counts;
  const columns = [
    { label: 'Employee', render: (r) => <EmployeeName row={r} /> },
    { label: 'Department', render: (r) => r.department || '–' },
    { label: 'Designation', render: (r) => r.designation || '–' },
    { label: 'Salary structure', render: (r) => r.salary_structure || '–' },
    { label: 'Status', render: (r) => (
      <>
        <Badge variant={LABELS[r.category][1]}>{LABELS[r.category][0]}</Badge>
        {r.issue && <span className="block mt-1 text-xs text-brand-grey max-w-64">{r.issue}</span>}
      </>
    ) },
    { label: 'Action', render: (r) => (
      page.canExclude(r) ? <button type="button" className={linkButton} aria-label={`Exclude ${r.employee_name}`} onClick={() => page.exclude([r])}>Exclude</button>
        : page.canReinclude(r) ? <button type="button" className={linkButton} aria-label={`Re-include ${r.employee_name}`} onClick={() => page.reinclude(r)}>Re-include</button> : null
    ) },
  ];
  return (
    <div className="space-y-4">
      <div data-testid="employee-counts">
        <Figures items={[
          ['Employees considered', c.considered], ['Eligible', c.eligible], ['Selected for drafts', c.selected],
          ['Manually excluded', c.excluded], ['Missing structure', c.missing_structure], ['Not payable', c.not_payable],
          ['Already submitted', c.submitted], ['Existing drafts', c.drafts], ['Requiring attention', c.attention],
        ]} />
      </div>
      {review.rows.length > 0 && (
        <div className="rounded-xl border border-gray-200 dark:border-slate-700">
          <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} className="flex w-full items-center justify-between gap-3 p-4 text-left font-bold text-brand-black dark:text-slate-50">
            <span>Included Employees: {c.selected} of {c.eligible}</span>
            <ChevronDown className={`h-5 w-5 shrink-0 transition-transform ${open ? 'rotate-180' : ''}`} />
          </button>
          {open && (
            <div className="space-y-4 border-t border-gray-200 dark:border-slate-700 p-4">
              <ListFilter filter={filter} />
              <SelectionBar selection={selection}>
                <Button size="sm" variant="danger" onClick={() => page.exclude(visible.filter((r) => selection.picked.includes(r.employee)))}>Exclude {people(selection.picked.length)}</Button>
              </SelectionBar>
              <PayrollTable label="Included employees" columns={columns} rows={visible} selection={selection.ids.size ? selection : null} empty="No employee matches the search." />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
