import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { cleanup, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithToast, axeViolations } from './helpers.jsx';
import { payrollOverview, payrollRow } from '../../e2e/mock-data.js';

vi.mock('../../src/api/client', async (orig) => ({ ...(await orig()), callApi: vi.fn() }));
import { callApi } from '../../src/api/client';
import { RunPayrollWizard } from '../../src/modules/payroll/RunPayrollWizard';
import { ConfirmHost } from '../../src/components/common/ConfirmDialog';
import { PayrollDashboard } from '../../src/modules/payroll/PayrollDashboard';
import { AssignSalaryStructureModal } from '../../src/modules/payroll/AssignSalaryStructureModal';

const emp = (n) => ({ name: `E${n}`, employee_name: `Person ${n}` });
const person = payrollRow;
const overview = (rows, over) => ({ data: payrollOverview(rows, over) });

beforeEach(() => { callApi.mockReset(); });

const mountWizard = (onExecutePayroll = vi.fn().mockResolvedValue({ created: 1 })) => {
  renderWithToast(<><RunPayrollWizard company="Acme" month={11} year={2026} onExecutePayroll={onExecutePayroll} onViewSalarySlips={() => {}} onRefresh={() => {}} /><ConfirmHost /></>);
  return onExecutePayroll;
};
const generate = (name = /generate drafts/i) => screen.findByRole('button', { name });
const requests = (method) => callApi.mock.calls.filter(([m]) => m.endsWith(`payroll.${method}`)).map(([, params]) => params);
// Answers by method name; a function gets the parameters, an Error is thrown.
const serve = (answers) => callApi.mockImplementation(async (method, params) => {
  const answer = answers[method.split('.').pop()];
  const value = typeof answer === 'function' ? answer(params) : answer;
  if (value instanceof Error) throw value;
  return value;
});

describe('Run payroll rules (UI)', () => {
  it('blocks the run when nobody has a salary structure', async () => {
    callApi.mockResolvedValue(overview([person(1, 'missing_structure'), person(2, 'missing_structure')]));
    mountWizard();
    expect(await screen.findByTestId('run-payroll-readiness-warning')).toHaveTextContent(/can't run yet/i);
    expect(await generate()).toBeDisabled();
    expect(screen.queryByTestId('confirm-period')).toBeNull();
  });

  it('counts the employees and requires period + missing structure acknowledgement', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValue(overview([person(1), person(2), person(3, 'missing_structure')]));
    const run = mountWizard();
    const start = await generate('Generate Drafts for 2 Employees');
    expect(screen.getByText('Included Employees: 2 of 2')).toBeInTheDocument();
    expect(screen.getByText(/Person 3 \(E3\)/)).toBeInTheDocument();
    expect(start).toBeDisabled();

    await user.click(screen.getByTestId('confirm-period'));
    expect(start).toBeDisabled(); // missing structures still not acknowledged
    await user.click(screen.getByTestId('ack-excluded'));
    expect(start).toBeEnabled();

    await user.click(start);
    expect(run).toHaveBeenCalledWith('Acme', '2026-11-01', '2026-11-30', { eligibilitySnapshot: 'SNAP1', acknowledgedExcluded: ['E3'] });
  });

  it('re-checks right before running and drops the confirmation when eligibility changed', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValueOnce(overview([person(1), person(2, 'missing_structure')]));
    const run = mountWizard();
    const start = await generate();
    await user.click(screen.getByTestId('confirm-period'));
    await user.click(screen.getByTestId('ack-excluded'));
    expect(start).toBeEnabled();

    callApi.mockResolvedValueOnce(overview([person(1), person(2), person(3, 'missing_structure')], { snapshot: 'SNAP2' }));
    await user.click(start);
    expect(await screen.findByTestId('eligibility-changed')).toHaveTextContent(/changed/i);
    expect(run).not.toHaveBeenCalled();
    expect(screen.getByTestId('ack-excluded')).not.toBeChecked();
    expect(screen.getByTestId('confirm-period')).not.toBeChecked();
    expect(await generate()).toBeDisabled();
  });

  it('lists employees who are not payable this period', async () => {
    callApi.mockResolvedValue(overview([person(1)], { not_applicable: [{ name: 'E9', employee_name: 'Zed', reason: 'Relieved before the payroll period' }] }));
    mountWizard();
    expect(await screen.findByTestId('not-applicable')).toHaveTextContent(/Zed \(Relieved before the payroll period\)/);
  });

  it('needs only the period confirmation when every structure is there', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValue(overview([person(1)]));
    mountWizard();
    const start = await generate('Generate Drafts for 1 Employee');
    expect(screen.queryByTestId('ack-excluded')).toBeNull();
    await user.click(screen.getByTestId('confirm-period'));
    expect(start).toBeEnabled();
  });

  it('shows the reason of the server when the period cannot be loaded', async () => {
    callApi.mockRejectedValue(new Error('Payroll can be prepared for past months, this month and next month only.'));
    mountWizard();
    expect(await screen.findByRole('alert')).toHaveTextContent(/this month and next month only/);
    expect(await generate()).toBeDisabled();
  });

  it('sends one request for a double click', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValue(overview([person(1)]));
    const run = mountWizard();
    await user.click(await screen.findByTestId('confirm-period'));
    await user.dblClick(await generate());
    await waitFor(() => expect(run).toHaveBeenCalled());
    expect(run).toHaveBeenCalledTimes(1);
  });

  it('wizard has no axe violations (excluding colour contrast)', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValue(overview([person(1), person(2, 'missing_structure')]));
    mountWizard();
    await user.click(await screen.findByRole('button', { name: /included employees/i }));
    expect(await axeViolations(document.body)).toEqual([]);
  });
});

describe('Employees before the drafts', () => {
  const three = [person(1), person(2, 'not_prepared', { department: 'Sales' }), person(3, 'excluded', { issue: 'Payment on hold', exclusion: { reason: 'Payment on hold' } })];

  it('excludes the selected visible employees and shows the counts of the server', async () => {
    const user = userEvent.setup();
    serve({ get_payroll_eligibility: overview(three), exclude_employees: { ...overview([person(1), person(2, 'excluded'), three[2]], { snapshot: 'SNAP2' }), message: '1 employee(s) excluded from this payroll.' } });
    mountWizard();
    await user.click(await screen.findByRole('button', { name: 'Included Employees: 2 of 3' }));
    await user.click(screen.getByRole('button', { name: 'Select visible (2)' }));
    expect(screen.getByText('2 selected')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Department'), 'Sales'); // Person 1 is hidden now
    expect(screen.getByText('1 selected')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Department'), '');
    expect(screen.getByText('1 selected')).toBeInTheDocument(); // and does not come back selected
    await user.click(screen.getByRole('button', { name: 'Exclude 1 Employee' }));

    const dialog = within(await screen.findByRole('dialog', { name: 'Exclude Person 2' }));
    expect(dialog.getByText(/can be processed later through supplementary payroll/)).toBeInTheDocument();
    await user.click(dialog.getByRole('button', { name: 'Confirm Exclusion' }));
    expect(dialog.getByRole('alert')).toHaveTextContent('Choose a reason');
    await user.selectOptions(dialog.getByLabelText('Reason'), 'Other');
    await user.click(dialog.getByRole('button', { name: 'Confirm Exclusion' }));
    expect(dialog.getByRole('alert')).toHaveTextContent('Write remarks');
    expect(requests('exclude_employees')).toEqual([]);
    await user.type(dialog.getByLabelText('Remarks'), 'Joining documents');
    await user.click(dialog.getByRole('button', { name: 'Confirm Exclusion' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(requests('exclude_employees')).toEqual([expect.objectContaining({ employees: '["E2"]', reason: 'Other', remarks: 'Joining documents', snapshot: 'SNAP1' })]);
    expect(await generate('Generate Drafts for 1 Employee')).toBeInTheDocument();
  });

  it('keeps the dialog open with the reason when the server refuses', async () => {
    const user = userEvent.setup();
    serve({ get_payroll_eligibility: overview(three), exclude_employees: new Error('Employees or salary slips changed since this page was loaded.') });
    mountWizard();
    await user.click(await screen.findByRole('button', { name: /included employees/i }));
    await user.click(screen.getByRole('button', { name: 'Exclude Person 1' }));
    await user.selectOptions(screen.getByLabelText('Reason'), 'Payment on hold');
    await user.click(screen.getByRole('button', { name: 'Confirm Exclusion' }));
    expect(await screen.findByText(/changed since this page was loaded/)).toHaveAttribute('role', 'alert');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('re-includes only after a confirmation', async () => {
    const user = userEvent.setup();
    serve({ get_payroll_eligibility: overview(three), reinclude_employee: { ...overview([person(1), person(2), person(3)]), message: 'Employee re-included.' } });
    mountWizard();
    await user.click(await screen.findByRole('button', { name: /included employees/i }));
    await user.click(screen.getByRole('button', { name: 'Re-include Person 3' }));
    expect(requests('reinclude_employee')).toEqual([]);
    await user.click(await screen.findByTestId('confirm-ok'));
    expect(await generate('Generate Drafts for 3 Employees')).toBeInTheDocument();
  });

  it('has nothing to generate when everybody is excluded', async () => {
    callApi.mockResolvedValue(overview([three[2]]));
    mountWizard();
    expect(await screen.findByTestId('all-excluded')).toBeInTheDocument();
    expect(screen.queryByTestId('confirm-period')).toBeNull();
    expect(await generate('Generate Drafts')).toBeDisabled();
  });

  it('shows an HR User no exclusion and an Accounts Manager no change at all', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValue(overview(three, { actions: { exclude: false, prepare_supplementary: false } }));
    mountWizard();
    await user.click(await screen.findByRole('button', { name: /included employees/i }));
    expect(screen.queryByRole('button', { name: /^(exclude|re-include)/i })).toBeNull();
    expect(screen.queryByRole('checkbox', { name: /select/i })).toBeNull();
    cleanup();
    callApi.mockResolvedValue(overview(three, { actions: { prepare: false, exclude: false, prepare_supplementary: false } }));
    mountWizard();
    expect(await screen.findByText(/read only/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /generate|assign structure/i })).toBeNull();
    expect(screen.queryByTestId('confirm-period')).toBeNull();
  });
});

describe('Payroll review', () => {
  const loan = { gross_pay: 50100, loan_repayment: 22722041, regular_deduction: 0, net_pay: -22671941, issue: 'Net pay is negative' };
  const rows = [person(1, 'ready'), person(2, 'held', loan), person(3, 'submitted'), person(4, 'excluded', { issue: 'Payment on hold', salary_slip: 'SS-4', net_pay: 70 }), person(5, 'failed', { issue: 'Broken' })];
  const cancelled = [{ salary_slip: 'SS-4', employee: 'E4', employee_name: 'Person 4', status: 'Cancelled', gross_pay: 80, regular_deduction: 10, loan_repayment: 0, net_pay: 70 }];
  const calculation = { data: { salary_slip: 'SS-2', earnings: [{ label: 'Basic', amount: 50100 }], deductions: [], loans: [{ loan: 'LOAN-1', total: 22722041 }], gross_pay: 50100, regular_deduction: 0, loan_repayment: 22722041, net_pay: -22671941, payment_days: 30, total_working_days: 30 } };
  const openReview = async (user, answer, more = {}) => {
    serve({ get_payroll_eligibility: answer, get_salary_calculation: calculation, ...more });
    mountWizard();
    await user.click(await screen.findByRole('button', { name: /review salary slips/i }));
  };
  const row = (n) => screen.getAllByText(`Person ${n}`)[0].closest('tr');

  it('separates every status and shows the payable total of the server', async () => {
    const user = userEvent.setup();
    await openReview(user, overview(rows, { payroll: { cancelled } }));
    const badges = [[1, 'Ready'], [2, 'Held'], [3, 'Submitted'], [4, 'Excluded'], [5, 'Failed']];
    for (const [n, text] of badges) expect(within(row(n)).getByText(text)).toBeInTheDocument();
    expect(screen.getByTestId('review-payable')).toHaveTextContent('Net payable₹90.00');
    expect(screen.getByTestId('review-counts')).toHaveTextContent('Ready for submission1Held1Manually excluded1Already submitted1Failed1');
    const submit = screen.getByRole('button', { name: 'Submit Payroll for 1 Employee' });
    expect(submit).toBeDisabled();
    expect(submit).toHaveAccessibleDescription('Correct or exclude every employee who is not ready.');
    await user.click(screen.getByRole('button', { name: 'Held 1' }));
    expect(screen.queryByText('Person 1')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Cancelled 1' }));
    expect(within(row(4)).getByText('SS-4')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^(exclude|re-include|recalculate) /i })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'All 5' }));
    await user.type(screen.getByLabelText('Search employees'), 'E3');
    expect(screen.queryByText('Person 1')).toBeNull();
    expect(screen.getByTestId('review-payable')).toHaveTextContent('₹90.00'); // a search is not a total
    expect(await axeViolations(document.body)).toEqual([]);
  });

  it('explains a negative salary and only suggests the reason', async () => {
    const user = userEvent.setup();
    await openReview(user, overview(rows.slice(0, 2)));
    await user.click(screen.getByRole('button', { name: 'View Calculation of Person 2' }));
    expect(await screen.findByTestId('salary-calculation')).toHaveTextContent('₹2,26,71,941.00 more than the earnings');
    expect(screen.getByRole('button', { name: 'View Loan LOAN-1' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Exclude Person 2' }));
    expect(screen.getByLabelText('Reason')).toHaveValue('');
    await user.click(screen.getByRole('button', { name: /use “loan repayment issue”/i }));
    expect(screen.getByLabelText('Reason')).toHaveValue('Loan repayment issue');
    expect(screen.getByText(/SS-2 will be cancelled and kept/)).toBeInTheDocument();
    expect(await axeViolations(document.body)).toEqual([]);
  });

  it('shows a re-included employee who is still held', async () => {
    const user = userEvent.setup();
    const before = [person(1, 'ready'), person(2, 'excluded', { issue: 'Loan repayment issue', salary_slip: 'SS-2' })];
    await openReview(user, overview(before), { reinclude_employee: { ...overview([before[0], person(2, 'held', { ...loan, salary_slip: 'SS-9' })]), message: 'Employee re-included with new draft salary slip SS-9.' } });
    await user.click(within(row(2)).getByRole('button', { name: 'Re-include Person 2' }));
    await user.click(await screen.findByTestId('confirm-ok'));
    expect(await screen.findByText(/still negative, so it stays held/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Held 1' })).toHaveAttribute('aria-pressed', 'true');
    expect(await screen.findByTestId('salary-calculation')).toBeInTheDocument();
  });

  it('offers one submission at a time and says who follows later', async () => {
    const user = userEvent.setup();
    const main = { payroll_entry: 'PE-1', run_type: 'Main', employees: 2, allowed: true, reason: null };
    const extra = { payroll_entry: 'PE-2', run_type: 'Supplementary', employees: 1, allowed: false, reason: 'The main payroll must be submitted first.' };
    await openReview(user, overview([person(1, 'ready'), person(2, 'ready'), person(3, 'ready', { payroll_entry: 'PE-2' })], { payroll: { submission: { runs: [main, extra] } } }));
    expect(screen.getAllByRole('button', { name: /^submit /i }).map((b) => b.textContent)).toEqual(['Submit Payroll for 2 Employees']);
    expect(screen.getByTestId('supplementary-later')).toHaveTextContent('3 Employees ready: 2 in the main payroll and 1 in a supplementary payroll.');
    expect(screen.queryByText(/must be submitted first/)).toBeNull();
  });

  it('shows the supplementary submission when the main payroll is done', async () => {
    const user = userEvent.setup();
    const extra = { payroll_entry: 'PE-2', run_type: 'Supplementary', employees: 1, allowed: true, reason: null };
    await openReview(user, overview([person(1, 'submitted'), person(3, 'ready', { payroll_entry: 'PE-2' })], { payroll: { main_completed: true, submission: { runs: [extra] } } }));
    expect(screen.getByRole('button', { name: 'Submit Supplementary Payroll for 1 Employee' })).toBeEnabled();
    expect(screen.queryByTestId('supplementary-later')).toBeNull();
  });

  it('generates nothing beside a payroll made outside HR Operations', async () => {
    callApi.mockResolvedValue(overview([person(1, 'ready'), person(2)], { payroll: { main_blocked: 'PE-OLD' } }));
    mountWizard();
    expect(await screen.findByTestId('main-blocked')).toHaveTextContent('PE-OLD');
    expect(await generate('Generate Drafts for 1 Employee')).toBeDisabled();
    expect(screen.queryByTestId('confirm-period')).toBeNull();
  });

  it('warns while test mode opens every month', async () => {
    callApi.mockResolvedValue({ ...overview([person(1)]), data: { ...overview([person(1)]).data, test_mode: true } });
    mountWizard();
    expect(await screen.findByTestId('test-mode')).toHaveTextContent('Switch it off before real salaries');
  });

  it('discards old payroll only after confirmation', async () => {
    const user = userEvent.setup();
    const old = { main_blocked: 'PE-OLD', old_payroll: { runs: ['PE-OLD'], slips: ['S1', 'S2'], submitted: 1 } };
    callApi.mockResolvedValue(overview([person(1, 'ready')], { payroll: old }));
    mountWizard();
    const calls = () => callApi.mock.calls.filter(([m]) => /discard_old_payroll/.test(m)).length;
    await user.click(await screen.findByRole('button', { name: 'Discard Old Payroll' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent(/2 salary slips.*1 of them submitted.*owe these amounts again/);
    expect(calls()).toBe(0);
    callApi.mockResolvedValue(overview([person(1)]));
    await user.click(within(dialog).getByRole('button', { name: 'Discard Old Payroll' }));
    await waitFor(() => expect(calls()).toBe(1));
    await waitFor(() => expect(screen.queryByTestId('main-blocked')).toBeNull());
  });

  it('allows no change of a period that is submitted, except new drafts', async () => {
    const user = userEvent.setup();
    await openReview(user, overview([person(1, 'submitted'), person(2, 'excluded')], { payroll: { main_completed: true, main_entry: 'PE-1' } }));
    expect(screen.queryByRole('button', { name: /^(exclude|re-include|recalculate|submit payroll) /i })).toBeNull();
  });
});

describe('Pending employees', () => {
  const pendingRow = (n, extra = {}) => ({ employee: `E${n}`, employee_name: `Person ${n}`, category: 'excluded', original_entry: 'PE-1', reason: 'Payment on hold', excluded_on: '2026-12-01 10:00:00', eligibility: 'Eligible', resolution: 'Excluded', can_select: true, ...extra });
  const rows = [person(1, 'submitted'), person(2, 'excluded'), person(3, 'excluded')];

  it('prepares a supplementary payroll for the selected employees only', async () => {
    const user = userEvent.setup();
    serve({
      get_payroll_eligibility: overview(rows, { payroll: { main_completed: true, main_entry: 'PE-1' }, pendingRows: [pendingRow(2), pendingRow(3)] }),
      calculate_pending_employee: { data: { earnings: [], deductions: [], loans: [], gross_pay: 100, regular_deduction: 0, loan_repayment: 0, net_pay: 100 } },
    });
    const run = mountWizard();
    const pending = within(await screen.findByTestId('pending-employees'));
    expect(screen.queryByRole('button', { name: /generate drafts/i })).toBeNull();
    await user.click(pending.getByRole('checkbox', { name: 'Select Person 3' }));
    await user.click(pending.getByRole('button', { name: 'Review Selected' }));
    expect(await pending.findByText('₹100.00', { selector: 'strong' })).toBeInTheDocument();
    expect(requests('calculate_pending_employee')).toEqual([expect.objectContaining({ employee: 'E3' })]);
    await user.click(pending.getByRole('button', { name: 'Generate Supplementary Payroll for 1 Employee' }));
    expect(run).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Generate Drafts for 1 Employee' }));
    await waitFor(() => expect(run).toHaveBeenCalledWith('Acme', '2026-11-01', '2026-11-30', { eligibilitySnapshot: 'SNAP1', acknowledgedExcluded: [], employees: ['E3'] }));
  });

  it('cannot select anyone before the main payroll is completed', async () => {
    const user = userEvent.setup();
    callApi.mockResolvedValue(overview([person(1, 'ready'), person(2, 'excluded')], { pendingRows: [pendingRow(2, { can_select: false })] }));
    mountWizard();
    await user.click(await screen.findByRole('button', { name: /review salary slips/i }));
    const pending = within(await screen.findByTestId('pending-employees'));
    expect(pending.getByText(/after the main payroll is officially completed/)).toBeInTheDocument();
    expect(pending.queryByRole('checkbox')).toBeNull();
    expect(pending.getByRole('button', { name: /re-include/i })).toBeInTheDocument();
  });

  it('shows the history of an employee', async () => {
    const user = userEvent.setup();
    serve({
      get_payroll_eligibility: overview([person(1, 'ready'), person(2, 'excluded')]),
      get_exclusion_history: { data: [{ on: '2026-12-01 10:00:00', by: 'hr@example.com', event: 'Excluded', reason: 'Payment on hold', remarks: 'Waiting' }] },
    });
    mountWizard();
    await user.click(await screen.findByRole('button', { name: /review salary slips/i }));
    await user.click(screen.getByRole('button', { name: 'View Exclusion History of Person 2' }));
    expect(await screen.findByTestId('exclusion-history')).toHaveTextContent(/Excluded: Payment on hold.*by hr@example.comWaiting/);
    expect(await axeViolations(document.body)).toEqual([]);
  });
});

describe('Official submission', () => {
  const ready = [person(1, 'ready'), person(2, 'ready')];
  const confirmation = (over = {}) => ({ data: {
    payroll_entry: 'PE-1', company: 'Acme', start_date: '2026-11-01', end_date: '2026-11-30', posting_date: '2026-11-30', run_type: 'Main', currency: 'INR', precision: 2, snapshot: 'PAY1',
    totals: { employee_count: 2, gross_pay: 200, deductions: 15, loan_principal: 4, loan_interest: 1, loan_other: 0, loan_repayment: 5, employer_contribution: 7, net_pay: 180, rounded_payable: null },
    counts: { excluded: 1, submitted: 0, missing_structure: 0, not_prepared: 0, pending: 1 },
    employees: [{ employee: 'E1', employee_name: 'Person 1', gross_pay: 100, deductions: 10, loan_repayment: 0, net_pay: 90 }], excluded: [{ employee: 'E3', employee_name: 'Person 3', reason: 'Payment on hold' }],
    accounting: { accrual: [{ account: 'Salary - A', debit: 200, credit: 0 }, { account: 'Payable - A', debit: 0, credit: 200 }], loans: [], journal_entries: 1 },
    blockers: [], changes: [], recalculated: true, can_submit: true, ...over } });
  const done = { name: 'PAY-SUB-1', payroll_entry: 'PE-1', run_type: 'Main', status: 'Completed', confirmed_by: 'hr@example.com', confirmed_on: '2026-12-01 10:00:00', completed_on: '2026-12-01 10:00:05', changes: [], employee_count: 2, submitted_count: 2, excluded_count: 1, gross_pay: 200, deductions: 15, loan_repayment: 5, employer_contribution: 7, net_pay: 180 };
  const details = (payslips) => ({ data: { name: 'PAY-SUB-1', documents: { 'Journal Entry': [{ name: 'JV-1', purpose: 'Salary accrual', amount: 200 }] }, can_open: { 'Journal Entry': true, 'Payroll Entry': true }, ledger: [], payslips } });
  const open = async (user, answers) => {
    serve({ get_payroll_eligibility: overview(ready), get_payroll_confirmation: confirmation(), ...answers });
    mountWizard();
    await user.click(await screen.findByRole('button', { name: /review salary slips/i }));
    await user.click(screen.getByRole('button', { name: 'Submit Payroll for 2 Employees' }));
    return within(await screen.findByRole('dialog'));
  };

  it('submits once, only after the checkbox, and shows the result of the server', async () => {
    const user = userEvent.setup();
    const loads = [overview(ready), overview([person(1, 'submitted'), person(2, 'submitted')], { submissions: [done], payroll: { main_completed: true } })];
    const dialog = await open(user, {
      get_payroll_eligibility: () => (loads.length > 1 ? loads.shift() : loads[0]),
      submit_payroll: () => new Promise((r) => { setTimeout(() => r({ data: { submission: 'PAY-SUB-1', job: null } }), 50); }),
      get_payroll_submission: details({ enabled: true, sent: 1, queued: 0, waiting: 0, failed: 1, no_address: 0, can_retry: true, problems: [{ employee_name: 'Person 2', reason: 'Refused' }] }),
      retry_payslip_emails: { message: '1 payslip email(s) queued again.' },
    });
    const confirm = await dialog.findByRole('button', { name: 'Confirm Official Submission' });
    expect(confirm).toBeDisabled();
    expect(dialog.getByTestId('accounting-preview')).toHaveTextContent('Total₹200.00₹200.00');
    expect(dialog.getByText(/Salary payment is a separate action/)).toBeInTheDocument();
    expect(await axeViolations(document.body)).toEqual([]);
    await user.click(dialog.getByRole('checkbox', { name: /I have reviewed the selected employees/ }));
    await user.dblClick(confirm);
    const result = within(await screen.findByTestId('submission-result'));
    expect(requests('submit_payroll')).toEqual([{ payroll_entry_id: 'PE-1', snapshot: 'PAY1', confirmed: 1 }]);
    expect(result.getByRole('heading', { name: 'Payroll Submitted Successfully' })).toHaveFocus();
    expect(await result.findByText(/The payroll is submitted and correct/)).toBeInTheDocument();
    expect(await axeViolations(document.body)).toEqual([]);
    await user.click(result.getByRole('button', { name: 'Send Missing Payslips' }));
    expect(requests('retry_payslip_emails')).toHaveLength(1);
    await user.click(result.getByRole('button', { name: 'View Submission History' }));
    expect(await screen.findByTestId('submission-history')).toHaveTextContent('PAY-SUB-1');
  });

  it('explains what blocks the submission, with a link to the record', async () => {
    const user = userEvent.setup();
    const dialog = await open(user, { get_payroll_confirmation: confirmation({ can_submit: false, accounting: null, blockers: [{ code: 'account', message: 'The account is not set.', document_type: 'Salary Component', document_name: 'Basic Pay' }] }) });
    expect(await dialog.findByTestId('submission-blockers')).toHaveTextContent('The account is not set.');
    expect(dialog.getByRole('link', { name: /Open Salary Component Basic Pay/ })).toHaveAttribute('href', '/app/salary-component/Basic%20Pay');
    expect(dialog.queryByRole('button', { name: 'Confirm Official Submission' })).toBeNull();
  });

  it('compares changed amounts and recalculates only those employees', async () => {
    const user = userEvent.setup();
    const changes = [{ employee: 'E2', employee_name: 'Person 2', salary_slip: 'SS-2', before: 90, now: 80, difference: -10, reason: 'Updated loan repayment.' }];
    const answers = [confirmation({ changes, can_submit: false }), confirmation({ snapshot: 'PAY2' })];
    const dialog = await open(user, { get_payroll_confirmation: () => (answers.length > 1 ? answers.shift() : answers[0]), recalculate_employee: { ...overview(ready, { snapshot: 'SNAP2' }), message: 'Recalculated.' } });
    expect(await dialog.findByTestId('changed-amounts')).toHaveTextContent('Person 2₹90.00₹80.00−₹10.00Updated loan repayment.');
    expect(dialog.queryByRole('checkbox')).toBeNull();
    await user.click(dialog.getByRole('button', { name: 'Recalculate Drafts' }));
    expect(await dialog.findByRole('button', { name: 'Confirm Official Submission' })).toBeDisabled();
    expect(requests('recalculate_employee')).toEqual([expect.objectContaining({ employee: 'E2' })]);
  });

  it('keeps the dialog with the reason after a failure and needs a new confirmation', async () => {
    const user = userEvent.setup();
    const dialog = await open(user, { submit_payroll: new Error('The accounting period is closed.') });
    await user.click(await dialog.findByRole('checkbox'));
    await user.click(dialog.getByRole('button', { name: 'Confirm Official Submission' }));
    expect(await dialog.findByText('The accounting period is closed.')).toBeInTheDocument();
    expect(await dialog.findByRole('checkbox')).not.toBeChecked();
    expect(screen.queryByTestId('submission-result')).toBeNull();
  });

  it('shows a failed attempt on the review', async () => {
    const user = userEvent.setup();
    const failed = { ...done, status: 'Failed', error: 'Loan repayment failed.' };
    serve({ get_payroll_eligibility: overview(ready, { submissions: [failed], payroll: { runs: [{ name: 'PE-1', run_type: 'Main', status: 'drafts_generated', status_label: 'Submission failed', draft_count: 2 }] } }) });
    mountWizard();
    await user.click(await screen.findByRole('button', { name: /review salary slips/i }));
    expect(screen.getByTestId('failed-submission')).toHaveTextContent(/No salary slip, loan repayment or accounting entry was saved.*Loan repayment failed\./);
  });

  it('follows a background submission to the result', async () => {
    const job = { id: 'J9', kind: 'submit', submission: 'PAY-SUB-1', status: 'running', start_date: '2026-11-01', end_date: '2026-11-30', stage: 'Verifying loan deductions', done: 3, total: 60 };
    const loads = [overview(ready, { job }), overview([person(1, 'submitted')], { job: { ...job, status: 'done' }, submissions: [done] })];
    serve({ get_payroll_eligibility: () => (loads.length > 1 ? loads.shift() : loads[0]), get_payroll_progress: { data: { job: { ...job, status: 'done' } } }, get_payroll_submission: details(null) });
    mountWizard();
    expect(await screen.findByText('Submitting payroll for November 2026')).toBeInTheDocument();
    expect(await screen.findByTestId('submission-result', {}, { timeout: 3000 })).toHaveTextContent('Payroll Submitted Successfully');
  });
});

describe('Payroll prepared without a job', () => {
  it('opens the review, not the result of an earlier submission', async () => {
    const user = userEvent.setup();
    const job = { id: 'J9', kind: 'submit', submission: 'PAY-SUB-1', status: 'done', start_date: '2026-11-01', end_date: '2026-11-30' };
    const submissions = [{ name: 'PAY-SUB-1', status: 'Completed' }];
    const loads = [overview([person(1)], { job, submissions }), overview([person(1, 'ready')], { job, submissions })];
    serve({ get_payroll_eligibility: () => (loads.length > 1 ? loads.shift() : loads[0]) });
    mountWizard();
    await user.click(await screen.findByTestId('confirm-period'));
    await user.click(await generate());
    await waitFor(() => expect(screen.getByTestId('review-counts')).toHaveTextContent('Ready for submission1'));
    expect(screen.queryByTestId('submission-result')).toBeNull();
  });
});

describe('Payroll in the background', () => {
  const job = (over = {}) => ({ id: 'J1', status: 'running', start_date: '2026-11-01', end_date: '2026-11-30', stage: 'Calculating salary slips', done: 4, total: 60, ...over });
  const follow = (loads, polls, more = {}) => serve({
    get_payroll_eligibility: () => (loads.length > 1 ? loads.shift() : loads[0]), get_payroll_progress: () => (polls.length > 1 ? polls.shift() : polls[0]), ...more });

  it('follows a started job and opens the review when it is done', async () => {
    const user = userEvent.setup();
    follow([overview([person(1)]), overview([person(1)]), overview([person(1, 'ready')], { job: job({ status: 'done' }) })], [{ data: { job: job() } }, { data: { job: job({ status: 'done' }) } }]);
    mountWizard(vi.fn().mockResolvedValue({ job: job({ status: 'queued', done: 0, total: 0 }) }));
    await user.click(await screen.findByTestId('confirm-period'));
    await user.click(await generate());
    await waitFor(() => expect(screen.getByTestId('payroll-progress')).toHaveTextContent('4 of 60 employees'), { timeout: 3000 });
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '4');
    await waitFor(() => expect(screen.getByTestId('review-counts')).toHaveTextContent('Ready for submission1'), { timeout: 4000 });
  }, 10000);

  it('resumes a running job after a page refresh', async () => {
    follow([overview([person(1)], { job: job() })], [{ data: { job: job() } }]);
    const run = mountWizard();
    expect(await screen.findByTestId('payroll-progress')).toHaveTextContent('You can leave this page');
    expect(run).not.toHaveBeenCalled();
  });

  it('waits without any progress when there is no worker, and can be cancelled', async () => {
    const user = userEvent.setup();
    const waiting = job({ status: 'queued', done: 0, total: 0, no_worker: true, stage: 'No background worker is running for long jobs.' });
    follow([overview([person(1)], { job: waiting }), overview([person(1)], { job: job({ status: 'cancelled' }) })], [{ data: { job: waiting } }], { cancel_payroll_job: { message: 'Cancelled.' } });
    mountWizard();
    expect(await screen.findByTestId('payroll-progress')).toHaveTextContent('No background worker is running');
    expect(screen.queryByRole('progressbar')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Cancel Waiting Run' }));
    expect(await screen.findByTestId('confirm-period')).toBeInTheDocument();
    expect(requests('cancel_payroll_job')).toHaveLength(1);
  });

  it('returns to step 1 with the reason when the job failed, ready for a retry', async () => {
    const user = userEvent.setup();
    const failed = job({ status: 'failed', error: 'Payroll eligibility changed.' });
    follow([overview([person(1)], { job: job() }), overview([person(1)], { job: failed })], [{ data: { job: failed } }]);
    mountWizard();
    await waitFor(() => expect(screen.getByTestId('eligibility-changed')).toHaveTextContent('saved nothing: Payroll eligibility changed.'), { timeout: 3000 });
    await user.click(screen.getByTestId('confirm-period'));
    expect(await generate()).toBeEnabled();
  }, 10000);

  it('waits while another month of the company is being prepared', async () => {
    follow([overview([person(1)], { job: job({ start_date: '2026-10-01', end_date: '2026-10-31' }) })], []);
    mountWizard();
    expect(await screen.findByTestId('other-job')).toHaveTextContent('2026-10-01 to 2026-10-31');
    expect(screen.queryByTestId('confirm-period')).toBeNull();
    expect(await generate()).toBeDisabled();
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
    expect(screen.getByText(/^3 draft and 0 submitted salary slips\. 2 employees still to prepare\./)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Review Payroll' })).toBeEnabled();
  });
  it('shows totals in the company currency and nothing to prepare for a read-only role', () => {
    renderWithToast(<PayrollDashboard readOnly month={11} year={2026} summary={{ ...base, payroll_status: 'drafts_generated', payroll_status_label: 'Drafts generated',
      draft_count: 1, submitted_count: 0, total_gross: 10, total_deductions: 1.5, total_net_payout: 8.5, currency: 'KWD', precision: 3, active_loans_count: 2, processed_slips_count: 1 }} />);
    expect(screen.getByText(/net KWD 8\.500\. Drafts are provisional/)).toBeInTheDocument();
    expect(screen.getByText('Active Employee Loans')).toBeInTheDocument();
    for (const name of [/run payroll/i, /add incentive/i, /new loan/i, /set up/i]) expect(screen.queryByRole('button', { name })).toBeNull();
    expect(screen.getByRole('button', { name: /view payslips/i })).toBeInTheDocument();
  });
  it('shows no figures when the server refuses the company', () => {
    renderWithToast(<PayrollDashboard summary={null} error="You do not have access to Employee records of this company." month={11} year={2026} />);
    expect(screen.getByTestId('payroll-refused')).toHaveTextContent('do not have access');
    expect(screen.queryByText('Active Employees')).toBeNull();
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
