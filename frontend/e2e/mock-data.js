// Pure mock data shared by the Playwright fixtures and the Lighthouse mock server.
export const PROFILE = {
  is_logged_in: true, user: 'hr@example.com', full_name: 'HR Admin', user_image: '', email: 'hr@example.com',
  roles: ['System Manager'], is_hr_admin: true, is_recruiter: true, is_interviewer: true, is_system_manager: true, is_employee: false,
  default_company: 'Acme', companies: [{ name: 'Acme', company_name: 'Acme', default_currency: 'INR' }],
};

export const summary = (over = {}) => ({
  company: 'Acme', active_employees: 10, assigned_structure_count: 10, missing_structure_count: 0, readiness_score: 100,
  active_loans_count: 0, pending_incentives_count: 0, total_incentives_amount: 0, processed_slips_count: 0,
  total_gross: 0, total_deductions: 0, total_net_payout: 0, is_fully_processed: false, ...over,
});

const emp = (n, extra = {}) => ({ name: `E${n}`, employee_name: `Person ${n}`, ...extra });
export { emp };

// The answer of get_payroll_eligibility and of every payroll change, built from review rows.
export const payrollOverview = (rows, over = {}) => {
  const n = (...c) => rows.filter((r) => c.includes(r.category)).length;
  const ready = rows.filter((r) => r.category === 'ready');
  const sum = (f) => ready.reduce((t, r) => t + (r[f] || 0), 0);
  const missing = rows.filter((r) => r.category === 'missing_structure');
  const drafts = n('ready', 'held');
  const { payroll, actions, pendingRows, not_applicable = [], ...rest } = over;
  return {
    snapshot: 'SNAP1', not_applicable,
    eligible: rows.filter((r) => r.category !== 'missing_structure').map((r) => ({ name: r.employee, employee_name: r.employee_name })),
    excluded: missing.map((r) => ({ name: r.employee, employee_name: r.employee_name, reason: r.issue })),
    pending: rows.filter((r) => ['not_prepared', 'failed'].includes(r.category)).map((r) => r.employee),
    exclusion_reasons: ['Negative net pay', 'Loan repayment issue', 'Payment on hold', 'Other'],
    submissions: [], actions: { submit: true, prepare: true, exclude: true, prepare_supplementary: true, view_exclusions: true, view_loans: true, ...actions },
    payroll: {
      status: drafts ? 'drafts_generated' : 'ready', status_label: drafts ? 'Drafts generated' : 'Ready to process', currency: 'INR', precision: 2,
      total_processed: drafts + n('submitted'), draft_count: drafts, submitted_count: n('submitted'), held_count: n('held'), main_completed: false, main_entry: drafts ? 'PE-1' : null,
      cancelled: [], runs: drafts ? [{ name: 'PE-1', run_type: 'Main', status: 'drafts_generated', status_label: 'Drafts generated', draft_count: drafts, submitted_count: 0 }] : [],
      submission: { runs: drafts ? [{ payroll_entry: 'PE-1', run_type: 'Main', employees: ready.length, allowed: !n('held', 'failed'), reason: n('held', 'failed') ? 'Correct or exclude every employee who is not ready.' : null }] : [] }, ...payroll,
    },
    review: {
      rows, pending: pendingRows || [],
      counts: {
        ready: n('ready'), held: n('held'), submitted: n('submitted'), other: n('other'), excluded: n('excluded'), failed: n('failed'), not_prepared: n('not_prepared'), missing_structure: missing.length,
        considered: rows.length + not_applicable.length, eligible: rows.length - missing.length, selected: n('not_prepared', 'failed'), not_payable: not_applicable.length, drafts,
        reviewed: rows.length - n('not_prepared', 'missing_structure'), attention: n('held', 'failed', 'missing_structure', 'other'),
      },
      payable: { gross_pay: sum('gross_pay'), regular_deduction: sum('regular_deduction'), loan_repayment: sum('loan_repayment'), net_pay: sum('net_pay') },
    },
    ...rest,
  };
};
export const payrollRow = (n, category = 'not_prepared', extra = {}) => ({
  employee: `E${n}`, employee_name: `Person ${n}`, category, department: 'Engineering', designation: 'Developer', salary_structure: 'Basic', issue: null, exclusion: null,
  ...(['ready', 'held', 'submitted'].includes(category) ? { salary_slip: `SS-${n}`, payroll_entry: 'PE-1', gross_pay: 100, regular_deduction: 10, loan_repayment: 0, net_pay: 90 } : {}), ...extra,
});

export const DEFAULTS = {
  'auth.get_current_user_profile': () => PROFILE,
  'recruitment.get_pipeline': () => ({ stages: { Open: [], Replied: [] } }),
  'recruitment.get_job_openings': () => ({ job_openings: [{ name: 'JO-1', job_title: 'Developer', status: 'Open', department: 'Engineering', designation: 'Developer', vacancies: 2, applicant_count: 3, publish: 1 }] }),
  'recruitment.get_my_interviews': () => ({ interviews: [] }),
  'recruitment.get_departments': () => ({ departments: ['Engineering'] }),
  'payroll.get_payroll_dashboard_summary': () => summary(),
  'payroll.get_salary_slips_summary': () => ({ slips: [] }),
  'payroll.get_active_loans': () => [],
  'payroll.get_recent_salary_structure_assignments': () => [],
  'payroll.get_salary_structures': () => [],
  'payroll.get_active_employees': () => [],
  'payroll.get_unassigned_employees': () => [],
  'payroll.get_payroll_eligibility': () => payrollOverview([payrollRow(1)]),
  'salary_structure.list_salary_structures': () => [],
  'salary_structure.list_salary_structure_assignments': () => [],
  'salary_structure.get_form_metadata': () => ({ components: [], companies: ['Acme'], currencies: ['INR'], modes_of_payment: [], letter_heads: [], payroll_frequencies: ['Monthly'] }),
  'diagnostics.check_system_health': () => ({ overall_status: 'healthy', checks: [] }),
  'exit.get_exit_pipeline': () => ({ separations: [] }),
  'onboarding.get_onboarding_pipeline': () => ({ onboardings: [] }),
  'offer_letter.get_offer_letters': () => ({ offers: [] }),
};

