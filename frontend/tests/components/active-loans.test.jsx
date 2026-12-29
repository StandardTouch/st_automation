import React from 'react';
import { it, expect } from 'vitest';
import { screen } from '@testing-library/react';
import { renderWithToast } from './helpers.jsx';
import { ActiveLoansView } from '../../src/modules/payroll/ActiveLoansView';

const loan = (name, status, next) => ({ name, status, applicant: 'E1', applicant_name: 'Person 1', loan_amount: 100, monthly_repayment_amount: 10, repayment_periods: 10, repayment_start_date: '2026-12-01', next_repayment_date: next });
const next = (name) => screen.getByText(name).closest('tr').cells[6].textContent;

it('shows a next repayment only for loans that still have one', () => {
  renderWithToast(<ActiveLoansView company="Acme" loans={[loan('L-OPEN', 'Disbursed', '2026-12-01'), loan('L-NEW', 'Sanctioned', null), loan('L-DONE', 'Closed', null)]} />);
  expect(next('L-OPEN')).toMatch(/1 Dec 2026/);
  expect(next('L-NEW')).toBe('Pending');
  expect(next('L-DONE')).toBe('-');
});
