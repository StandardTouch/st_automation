import { describe, it, expect } from 'vitest';
import { buildNavSections } from '../../src/components/layout/Sidebar';

const tabs = (profile) => buildNavSections(profile).filter((s) => s.visible).flatMap((s) => s.items).filter((i) => i.visible).map((i) => i.id);
const PAYROLL = ['payroll-command', 'run-payroll', 'salary-structures', 'loans', 'salary-slips'];
const payrollTabs = (profile) => tabs(profile).filter((t) => PAYROLL.includes(t));

describe('Payroll menu follows the payroll roles', () => {
  it('gives an Accounts Manager the read-only pages only', () => {
    expect(payrollTabs({ is_hr_admin: false, can_view_payroll: true, can_prepare_payroll: false, can_view_loans: true }))
      .toEqual(['payroll-command', 'run-payroll', 'loans', 'salary-slips']);
  });
  it('hides loans from an HR User', () => {
    expect(payrollTabs({ is_hr_admin: true, can_view_payroll: true, can_prepare_payroll: true, can_view_loans: false }))
      .toEqual(['payroll-command', 'run-payroll', 'salary-structures', 'salary-slips']);
  });
  it('keeps everything for an HR Manager and only own slips for an employee', () => {
    expect(payrollTabs({ is_hr_admin: true, can_view_payroll: true, can_prepare_payroll: true, can_view_loans: true })).toEqual(PAYROLL);
    expect(payrollTabs({ is_employee: true, can_view_payroll: false, can_view_loans: false })).toEqual(['salary-slips']);
  });
});
