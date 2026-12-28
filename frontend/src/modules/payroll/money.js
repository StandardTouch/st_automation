import { formatCurrency } from '../../api/client';

// Company currency and precision come from the server with every payroll response.
export const money = (amount, { currency = 'INR', precision = 2 } = {}) =>
  formatCurrency(amount, currency === 'INR' ? '₹' : `${currency} `, precision);
