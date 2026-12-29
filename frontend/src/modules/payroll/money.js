import { formatCurrency } from '../../api/client';

// Company currency and precision come from the server with every payroll response.
export const money = (amount, { currency = 'INR', precision = 2 } = {}) =>
  (amount < 0 ? '−' : '') + formatCurrency(Math.abs(Number(amount) || 0), currency === 'INR' ? '₹' : `${currency} `, precision);

export const STATUS_VARIANT = {
  drafts_generated: 'warning', processing: 'info', payroll_completed: 'success', payment_completed: 'success',
  requires_attention: 'danger', failed: 'danger',
};
