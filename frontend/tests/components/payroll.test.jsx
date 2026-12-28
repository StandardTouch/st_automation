import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithToast, axeViolations } from './helpers.jsx';

vi.mock('../../src/api/client', async (orig) => ({ ...(await orig()), callApi: vi.fn() }));
import { callApi } from '../../src/api/client';
import { RunPayrollWizard } from '../../src/modules/payroll/RunPayrollWizard';
import { PayrollDashboard } from '../../src/modules/payroll/PayrollDashboard';
import { AssignSalaryStructureModal } from '../../src/modules/payroll/AssignSalaryStructureModal';

const emp = (n) => ({ name: `E${n}`, employee_name: `Person ${n}` });
const eligibility = (eligible, excluded, snapshot = 'S1', not_applicable = []) => ({ data: { eligible, excluded, snapshot, not_applicable } });

beforeEach(() => { callApi.mockReset(); });

const mountWizard = (onExecutePayroll = vi.fn().mockResolvedValue({ successful: [], failed: [] })) => {
  renderWithToast(<RunPayrollWizard company="Acme" month={11} year={2026} onExecutePayroll={onExecutePayroll} onViewSalarySlips={() => {}} onRefresh={() => {}} />);
  return onExecutePayroll;
};

describe('Run payroll rules (UI)', () => {
  it('blocks the run when nobody has a salary structure', async () => {
    callApi.mockResolvedValue(eligibility([], [emp(1), emp(2)]));
    mountWizard();
    expect(await screen.findByTestId('run-payroll-readiness-warning')).toHaveTextContent(/can't run yet/i);
    expect(screen.getByRole('button', { name: /start payroll processing/i })).toBeDisabled();
    expect(screen.queryByTestId('confirm-period')).toBeNull();
  });

  it('lists included and excluded employees and requires period + exclusion acknowledgement', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValue(eligibility([emp(1), emp(2)], [emp(3)]));
    const run = mountWizard();
    const start = await screen.findByRole('button', { name: /start payroll processing/i });
    expect(screen.getByText(/Included: 2 employees/)).toBeInTheDocument();
    expect(screen.getByText(/Person 3 \(E3\)/)).toBeInTheDocument();
    expect(start).toBeDisabled();

    await user.click(screen.getByTestId('confirm-period'));
    expect(start).toBeDisabled(); // exclusions still not acknowledged
    await user.click(screen.getByTestId('ack-excluded'));
    expect(start).toBeEnabled();

    await user.click(start);
    expect(run).toHaveBeenCalledWith('Acme', '2026-11-01', '2026-11-30', { eligibilitySnapshot: 'S1', acknowledgedExcluded: ['E3'] });
  });

  it('re-checks right before running and drops the confirmation when eligibility changed', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValueOnce(eligibility([emp(1)], [emp(2)], 'S1'));
    const run = mountWizard();
    const start = await screen.findByRole('button', { name: /start payroll processing/i });
    await user.click(screen.getByTestId('confirm-period'));
    await user.click(screen.getByTestId('ack-excluded'));
    expect(start).toBeEnabled();

    // someone got a structure in the meantime -> new snapshot, different lists
    callApi.mockResolvedValueOnce(eligibility([emp(1), emp(2)], [emp(3)], 'S2'));
    await user.click(start);
    expect(await screen.findByTestId('eligibility-changed')).toHaveTextContent(/changed/i);
    expect(run).not.toHaveBeenCalled();
    expect(screen.getByTestId('ack-excluded')).not.toBeChecked();
    expect(screen.getByTestId('confirm-period')).not.toBeChecked();
    expect(screen.getByRole('button', { name: /start payroll processing/i })).toBeDisabled();
    expect(screen.getByText(/Person 3 \(E3\)/)).toBeInTheDocument();
  });

  it('lists employees who are not payable this period', async () => {
    callApi.mockResolvedValue(eligibility([emp(1)], [], 'S1', [{ name: 'E9', employee_name: 'Zed', reason: 'Relieved before the payroll period' }]));
    mountWizard();
    expect(await screen.findByTestId('not-applicable')).toHaveTextContent(/Zed \(Relieved before the payroll period\)/);
  });

  it('needs only the period confirmation when nobody is excluded', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValue(eligibility([emp(1)], []));
    mountWizard();
    const start = await screen.findByRole('button', { name: /start payroll processing/i });
    expect(screen.queryByTestId('ack-excluded')).toBeNull();
    await user.click(screen.getByTestId('confirm-period'));
    expect(start).toBeEnabled();
  });

  it('shows an error and keeps the run disabled when eligibility cannot be loaded', async () => {
    callApi.mockRejectedValue(new Error('boom'));
    mountWizard();
    expect(await screen.findByRole('alert')).toHaveTextContent('boom');
    expect(screen.getByRole('button', { name: /start payroll processing/i })).toBeDisabled();
  });

  it('wizard has no axe violations (excluding colour contrast)', async () => {
    callApi.mockResolvedValue(eligibility([emp(1)], [emp(2)]));
    const { container } = (() => { mountWizard(); return { container: document.body }; })();
    await screen.findByTestId('confirm-period');
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe('Existing payroll in the period', () => {
  const row = (n, status, extra = {}) => ({ salary_slip: `SS-${n}`, employee: `E${n}`, employee_name: `Person ${n}`, status, held: false, issue: null, gross_pay: 100, total_deduction: 10, net_pay: 90, ...extra });
  const payroll = (over = {}) => ({
    status: 'requires_attention', status_label: 'Requires attention', total_processed: 3, draft_count: 2, submitted_count: 1, held_count: 1,
    total_gross: 200, total_deductions: 20, total_net_payout: 180, pending_count: 1,
    rows: [row(1, 'Submitted'), row(2, 'Draft'), row(3, 'Draft', { held: true, issue: 'Net pay is negative' })],
    cancelled: [row(4, 'Cancelled')],
    runs: [{ name: 'PE-1', run_type: 'Legacy', status: 'requires_attention', status_label: 'Requires attention', draft_count: 2, submitted_count: 1 }],
    submission: { allowed: false, reason: 'Official submission is switched off.' }, ...over,
  });
  const withPayroll = (p, pending = ['E5']) => ({ data: { eligible: [{ ...emp(1), state: 'Submitted', salary_slip: 'SS-1' }, emp(5)], excluded: [], pending, snapshot: 'S1', payroll: p } });

  it('says how many already have a slip and prepares only the rest', async () => {
    callApi.mockResolvedValue(withPayroll(payroll()));
    mountWizard();
    expect(await screen.findByTestId('existing-payroll')).toHaveTextContent('already has 3 salary slips: 2 draft, 1 submitted, 1 held');
    expect(screen.getByTestId('pending-count')).toHaveTextContent('1 already has a salary slip. 1 still to prepare.');
    expect(screen.getByRole('button', { name: 'Prepare 1 Remaining Employee' })).toBeDisabled();
  });

  it('shows the status of each document after a refresh, never the state of the browser', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValue(withPayroll(payroll()));
    mountWizard();
    await user.click(await screen.findByRole('button', { name: /review salary slips/i }));
    const status = (name) => screen.getByText(new RegExp(name)).closest('tr').lastElementChild.textContent;
    expect([status('Person 1'), status('Person 2'), status('Person 3')]).toEqual(['Submitted', 'Draft', 'Held']);
    expect(screen.getByTestId('payroll-status')).toHaveTextContent('Requires attention');
    expect(screen.getByTestId('payroll-runs')).toHaveTextContent('PE-1');
    expect(screen.getByRole('button', { name: /submit official payroll/i })).toBeDisabled();
    expect(screen.getByText('Official submission is switched off.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cancelled (1)' }));
    expect(status('Person 4')).toBe('Cancelled');
    expect(await axeViolations(document.body)).toEqual([]);
  });

  it('offers nothing to submit once everything is submitted, and nothing to prepare', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValue(withPayroll(payroll({ status: 'payroll_completed', status_label: 'Payroll completed', draft_count: 0, submitted_count: 1, held_count: 0, total_processed: 1, rows: [row(1, 'Submitted')], cancelled: [] }), []));
    mountWizard();
    expect(await screen.findByRole('button', { name: /start payroll processing/i })).toBeDisabled();
    expect(screen.queryByTestId('confirm-period')).toBeNull();
    await user.click(screen.getByRole('button', { name: /review salary slips/i }));
    expect(screen.queryByRole('button', { name: /submit official payroll/i })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Back' }));
    expect(await screen.findByTestId('existing-payroll')).toBeInTheDocument();
  });

  it('sends one request for a double click', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValue({ data: { eligible: [emp(1)], excluded: [], pending: ['E1'], snapshot: 'S1' } });
    const run = mountWizard();
    await user.click(await screen.findByTestId('confirm-period'));
    await user.dblClick(screen.getByRole('button', { name: /start payroll processing/i }));
    await waitFor(() => expect(run).toHaveBeenCalled());
    expect(run).toHaveBeenCalledTimes(1);
  });

  it('explains why a later month cannot be drafted', async () => {
    callApi.mockResolvedValue({ data: { eligible: [emp(1)], excluded: [], pending: ['E1'], draft_block: 'Only next month.', snapshot: 'S1' } });
    mountWizard();
    expect(await screen.findByTestId('draft-block')).toHaveTextContent('Only next month.');
    expect(screen.getByRole('button', { name: /start payroll processing/i })).toBeDisabled();
  });
});

describe('Payroll dashboard banner', () => {
  const base = { active_employees: 10, assigned_structure_count: 10, missing_structure_count: 0, readiness_score: 100, is_fully_processed: false };
  const show = (summary) => renderWithToast(<PayrollDashboard summary={summary} month={11} year={2026} setMonth={() => {}} setYear={() => {}} onRunPayroll={() => {}} onAssignStructures={() => {}} onViewReadiness={() => {}} />);

  it('says Ready only when everyone has a structure', () => {
    show(base);
    expect(screen.getByTestId('payroll-readiness-pill')).toHaveTextContent('Ready for November 2026');
    expect(screen.getByRole('button', { name: /run payroll now/i })).toBeEnabled();
  });
  it('shows the status of existing salary slips instead of Ready', () => {
    show({ ...base, payroll_status: 'drafts_generated', payroll_status_label: 'Drafts generated', draft_count: 3, submitted_count: 0, pending_count: 2 });
    expect(screen.getByTestId('payroll-readiness-pill')).toHaveTextContent('Drafts generated');
    expect(screen.getByText('3 draft and 0 submitted salary slips. 2 employees still to prepare.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Review Payroll' })).toBeEnabled();
  });
  it('is blocked with 0 assigned', () => {
    show({ ...base, assigned_structure_count: 0, missing_structure_count: 10, readiness_score: 0 });
    expect(screen.getByTestId('payroll-readiness-pill')).toHaveTextContent('Action needed');
    expect(screen.queryByRole('button', { name: /run payroll now/i })).toBeNull();
    expect(screen.getByRole('button', { name: /set up salary structures/i })).toBeInTheDocument();
  });
  it('is partial with some assigned', () => {
    show({ ...base, assigned_structure_count: 6, missing_structure_count: 4, readiness_score: 60 });
    expect(screen.getByTestId('payroll-readiness-pill')).toHaveTextContent(/partly ready/i);
    expect(screen.getByRole('button', { name: /review & run payroll/i })).toBeInTheDocument();
  });
});

describe('Assign structure modal', () => {
  it('explains the dead end and disables Assign when no structures exist', async () => {
    callApi.mockImplementation((method) => Promise.resolve({ data: method.includes('get_salary_structures') ? [] : [emp(1)] }));
    const onCreate = vi.fn();
    const user = userEvent.setup();
    renderWithToast(<AssignSalaryStructureModal isOpen onClose={() => {}} company="Acme" onCreateStructure={onCreate} />);
    expect(await screen.findByTestId('assign-no-structures')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /assign structure/i })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: /create a salary structure/i }));
    expect(onCreate).toHaveBeenCalled();
  });
});
