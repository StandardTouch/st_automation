import React, { useEffect, useMemo, useState } from 'react';
import { Search } from 'lucide-react';

export const CATEGORY = {
  ready: ['Ready', 'success'], held: ['Held', 'danger'], excluded: ['Excluded', 'warning'],
  submitted: ['Submitted', 'info'], failed: ['Failed', 'danger'], other: ['Outside this payroll', 'default'],
  not_prepared: ['Not prepared', 'default'], missing_structure: ['Missing structure', 'warning'], cancelled: ['Cancelled', 'default'],
};

export const people = (n) => `${n} Employee${n === 1 ? '' : 's'}`;

// Search and department filter over a list of employees.
export function useListFilter(rows) {
  const [query, setQuery] = useState('');
  const [department, setDepartment] = useState('');
  const departments = useMemo(() => [...new Set(rows.map((r) => r.department).filter(Boolean))].sort(), [rows]);
  const q = query.trim().toLowerCase();
  const visible = rows.filter((r) => (!department || r.department === department) &&
    (!q || [r.employee_name, r.employee, r.designation].some((v) => (v || '').toLowerCase().includes(q))));
  return { visible, filter: { query, setQuery, department, setDepartment, departments } };
}

const field = 'bg-white dark:bg-slate-800 border border-gray-300 dark:border-slate-600 rounded-xl py-2 text-sm text-brand-black dark:text-slate-50';

export function ListFilter({ filter, children }) {
  return (
    <div className="flex flex-col sm:flex-row gap-2">
      <div className="relative flex-1">
        <Search className="h-4 w-4 absolute left-3 top-1/2 -translate-y-1/2 text-brand-grey" />
        <input type="search" aria-label="Search employees" placeholder="Search name, ID or designation" value={filter.query} onChange={(e) => filter.setQuery(e.target.value)} className={`${field} w-full pl-9 pr-3`} />
      </div>
      {filter.departments.length > 0 && (
        <select aria-label="Department" value={filter.department} onChange={(e) => filter.setDepartment(e.target.value)} className={`${field} px-3`}>
          <option value="">All departments</option>
          {filter.departments.map((d) => <option key={d} value={d}>{d}</option>)}
        </select>
      )}
      {children}
    </div>
  );
}

// Only employees that are visible and selectable can be selected. Anyone who is filtered out leaves
// the selection, so nobody is changed unseen.
export function useSelection(available) {
  const [picked, setPicked] = useState([]);
  const key = available.join('\n');
  useEffect(() => {
    const ids = new Set(key.split('\n'));
    setPicked((p) => p.filter((id) => ids.has(id)));
  }, [key]);
  const ids = new Set(available);
  return {
    ids,
    picked: picked.filter((id) => ids.has(id)),
    toggle: (id) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id])),
    all: () => setPicked(available),
    clear: () => setPicked([]),
  };
}

export function SelectionBar({ selection, children }) {
  if (!selection.ids.size) return null;
  return (
    <div data-testid="selection-bar" className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
      <span className="font-semibold text-brand-black dark:text-slate-50">{selection.picked.length} selected</span>
      <button type="button" onClick={selection.all} className="underline text-gray-700 dark:text-slate-200 py-1">Select visible ({selection.ids.size})</button>
      {selection.picked.length > 0 && <button type="button" onClick={selection.clear} className="underline text-gray-700 dark:text-slate-200 py-1">Clear selection</button>}
      {selection.picked.length > 0 && children}
    </div>
  );
}

// A table on wide screens, one block for each employee on a phone.
export function PayrollTable({ label, columns, rows, selection, renderExpanded, empty = 'No employees.' }) {
  if (!rows.length) return <p className="py-6 text-center text-sm text-brand-grey">{empty}</p>;
  const align = (c) => (c.right ? 'md:text-right' : '');
  return (
    <div role="region" aria-label={label} tabIndex={0} className="overflow-x-auto focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-red">
      <table className="w-full text-left text-sm block md:table">
        <thead className="hidden md:table-header-group">
          <tr className="border-b border-gray-200 dark:border-slate-700 text-brand-grey font-bold">
            {selection && <th className="pb-3 pr-3"><span className="sr-only">Select</span></th>}
            {columns.map((c) => <th key={c.label} className={`pb-3 pr-4 whitespace-nowrap ${align(c)}`}>{c.label}</th>)}
          </tr>
        </thead>
        <tbody className="block md:table-row-group divide-y divide-gray-200 dark:divide-slate-700">
          {rows.map((row) => {
            const id = row.key || row.employee;
            const expanded = renderExpanded?.(row);
            return (
              <React.Fragment key={id}>
                <tr data-employee={row.employee} className="block md:table-row py-3 md:py-0 align-top">
                  {selection && (
                    <td className="block md:table-cell md:py-3 pr-3">
                      {selection.ids.has(row.employee) && (
                        <label className="inline-flex items-center gap-2 py-1">
                          <input type="checkbox" className="h-4 w-4 accent-red-600" aria-label={`Select ${row.employee_name}`} checked={selection.picked.includes(row.employee)} onChange={() => selection.toggle(row.employee)} />
                          <span aria-hidden="true" className="md:hidden text-brand-grey">Select</span>
                        </label>
                      )}
                    </td>
                  )}
                  {columns.map((c) => (
                    <td key={c.label} className={`flex justify-between gap-4 md:table-cell py-1 md:py-3 md:pr-4 text-gray-700 dark:text-slate-200 ${align(c)}`}>
                      <span className="md:hidden shrink-0 text-brand-grey">{c.label}</span>
                      <div className="text-right md:[text-align:inherit] min-w-0">{c.render(row)}</div>
                    </td>
                  ))}
                </tr>
                {expanded && (
                  <tr className="block md:table-row"><td colSpan={columns.length + (selection ? 1 : 0)} className="block md:table-cell pb-4">{expanded}</td></tr>
                )}
              </React.Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function EmployeeName({ row }) {
  return (
    <>
      <span className="font-bold text-brand-black dark:text-slate-50">{row.employee_name}</span>
      <span className="block text-xs text-brand-grey">{row.employee}</span>
    </>
  );
}

export function Figures({ items, columns = 'grid-cols-2 sm:grid-cols-3' }) {
  return (
    <dl className={`grid gap-3 ${columns}`}>
      {items.map(([label, value, tone = 'text-brand-black dark:text-slate-50']) => (
        <div key={label} className="rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-900/60 px-4 py-3">
          <dt className="text-sm text-brand-grey">{label}</dt>
          <dd className={`mt-0.5 text-lg font-heading font-bold break-words ${tone}`}>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export const linkButton = 'underline underline-offset-2 text-gray-700 dark:text-slate-200 hover:text-brand-black dark:hover:text-white py-1 whitespace-nowrap';
