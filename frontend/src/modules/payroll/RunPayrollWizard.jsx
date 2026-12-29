import React, { useState, useEffect, useRef } from 'react';
import { PlayCircle, AlertCircle, FileText, RefreshCw, Check, Clock } from 'lucide-react';
import { AssignSalaryStructureModal } from './AssignSalaryStructureModal';
import { LoanDetailModal } from './LoanDetailModal';
import { EmployeeSelection } from './EmployeeSelection';
import { ExclusionDialog } from './ExclusionDialog';
import { HistoryDialog, SlipPreviewDialog } from './PayrollDialogs';
import { PayrollReview } from './PayrollReview';
import { SubmissionHistoryDialog, SubmissionResult, SubmitDialog } from './PayrollSubmission';
import { PendingEmployees } from './PendingEmployees';
import { people } from './PayrollTable';
import { Button } from '../../components/common/Button';
import { Badge } from '../../components/common/Badge';
import { confirmAction } from '../../components/common/ConfirmDialog';
import { useToast } from '../../components/common/Toast';
import { STATUS_VARIANT } from './money';
import { payrollApi } from '../../api/payrollApi';

const NO_ELIGIBILITY = { loading: false, error: '', eligible: [], excluded: [], notApplicable: [], pending: [], payroll: null, review: null, actions: {}, reasons: [], job: null, submissions: [], snapshot: '', testMode: false };

const isActive = (job) => job?.status === 'queued' || job?.status === 'running';

// One reading of the period. Loading it and every change answer with the same data.
const toEligibility = (data = {}) => ({
  ...NO_ELIGIBILITY,
  eligible: data.eligible || [],
  excluded: data.excluded || [],
  notApplicable: data.not_applicable || [],
  pending: data.pending || [],
  job: data.job || null,
  payroll: data.payroll || null,
  review: data.review || null,
  actions: data.actions || {},
  reasons: data.exclusion_reasons || [],
  submissions: data.submissions || [],
  snapshot: data.snapshot || '',
  testMode: !!data.test_mode,
});

const slipCounts = (p) => [
  `${p.draft_count || 0} draft`,
  `${p.submitted_count || 0} submitted`,
  p.held_count ? `${p.held_count} held` : '',
].filter(Boolean).join(', ');

export function RunPayrollWizard({
  company,
  month,
  year,
  onExecutePayroll,
  onViewSalarySlips,
  onRefresh,
  summary = null,
  onOpenSalaryStructures,
  setMonth,
  setYear
}) {
  // Eligibility comes from the backend (employees with a submitted salary
  // structure). The backend re-checks every rule when the run is requested.
  const [eligibility, setEligibility] = useState({ ...NO_ELIGIBILITY, loading: true });
  const [changedNotice, setChangedNotice] = useState('');
  const [ackPartial, setAckPartial] = useState(false);
  const [reloads, setReloads] = useState(0);
  const starting = useRef(false); // a double click must not send a second request
  const [periodConfirmed, setPeriodConfirmed] = useState(false);
  const [job, setJob] = useState(null); // a long run continues in the background on the server
  const [step, setStep] = useState(1); // 1: Ready to run, 2: Running, 3: Review, 4: Submitted
  const [progress, setProgress] = useState(null);
  const [dialog, setDialog] = useState(null); // { kind: 'exclude' | 'history' | 'slip' | 'loan' | 'submit' | 'submissions', ... }
  const [busy, setBusy] = useState(false);
  const [focus, setFocus] = useState(null); // the employee the review should show
  const openNext = useRef(false); // go to the review once the period is loaded again
  const [result, setResult] = useState(''); // the submission on the completion screen
  const pendingList = useRef(null);
  const { addToast } = useToast();
  const [isAssignStructureOpen, setIsAssignStructureOpen] = useState(false);

  const startDate = `${year}-${String(month).padStart(2, '0')}-01`;
  const lastDay = new Date(year, month, 0).getDate();
  const endDate = `${year}-${String(month).padStart(2, '0')}-${lastDay}`;

  useEffect(() => {
    if (!company) return undefined; // wait for the company so the first request is scoped
    let cancelled = false;
    setEligibility({ ...NO_ELIGIBILITY, loading: true });
    setStep(1); // a review of another company or period must not stay on screen
    setDialog(null);
    setFocus(null);
    setJob(null);
    setChangedNotice('');
    setAckPartial(false);
    setPeriodConfirmed(false);
    const openReview = openNext.current;
    openNext.current = false;
    payrollApi.getPayrollEligibility(company, startDate, endDate)
      .then((res) => {
        if (cancelled) return;
        const loaded = toEligibility(res.data);
        setEligibility(loaded);
        const last = loaded.job?.start_date === startDate ? loaded.job : null;
        if (isActive(last)) { // started earlier, here or by someone else
          setJob(last);
          setStep(2);
        } else if (openReview) {
          const done = last?.kind === 'submit' && last.id === openReview && loaded.submissions.find((s) => s.name === last.submission && s.status === 'Completed');
          setResult(done ? done.name : '');
          setStep(done ? 4 : 3);
        } else if (last?.status === 'failed' && loaded.pending.length > 0) {
          setChangedNotice(`The last run failed and saved nothing: ${last.error}`);
        }
      })
      .catch((err) => {
        if (!cancelled) setEligibility({ ...NO_ELIGIBILITY, error: err.message || 'Could not load payroll eligibility' });
      });
    return () => { cancelled = true; };
  }, [company, startDate, endDate, reloads]);

  // Follow the background run. Leaving or refreshing the page does not stop it.
  useEffect(() => {
    if (step !== 2 || !job) return undefined;
    let cancelled = false;
    let misses = 0;
    let timer;
    const poll = async () => {
      try {
        const { data } = await payrollApi.getProgress(company);
        if (cancelled) return;
        misses = 0;
        if (data?.job?.id === job.id && isActive(data.job)) {
          setProgress(data.job);
        } else {
          // A failed submission is explained on the review, a failed preparation on step 1.
          openNext.current = data?.job?.id === job.id && (data.job.status === 'done' || (data.job.kind === 'submit' && data.job.status === 'failed')) && job.id;
          if (openNext.current) onRefresh?.();
          setReloads((n) => n + 1); // after a failure step 1 shows the reason
          return;
        }
      } catch (err) {
        if (cancelled) return;
        misses += 1;
        if (misses >= 5) { setReloads((n) => n + 1); return; }
      }
      timer = setTimeout(poll, 2000);
    };
    setProgress(job);
    timer = setTimeout(poll, 1000);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [step, job, company]);

  const otherJob = isActive(eligibility.job) && eligibility.job.start_date !== startDate ? eligibility.job : null;
  const noneAssigned = !eligibility.loading && !eligibility.error && eligibility.eligible.length === 0;
  const partial = !eligibility.loading && eligibility.eligible.length > 0 && eligibility.excluded.length > 0;
  const existing = eligibility.payroll?.total_processed > 0 ? eligibility.payroll : null;
  const { payroll, review, actions } = eligibility;
  const mainCompleted = !!payroll?.main_completed; // from here on only a supplementary payroll is possible
  const toPrepare = mainCompleted ? 0 : eligibility.pending.length;
  const blockedBy = payroll?.main_blocked; // made outside HR Operations, nothing beside it could be submitted
  const allExcluded = !mainCompleted && toPrepare === 0 && review?.counts.excluded > 0 && !existing;
  const canStart = !!actions.prepare && !blockedBy && toPrepare > 0 && !eligibility.loading && !eligibility.error && eligibility.pending.length > 0 && !otherJob &&
    periodConfirmed && (eligibility.excluded.length === 0 || ackPartial);

  const monthNames = [
    '', 'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December'
  ];

  const handleStartPayroll = async (employees) => {
    if (starting.current) return;
    starting.current = true;
    try {
      await startPayroll(employees);
    } finally {
      starting.current = false;
    }
  };

  const startPayroll = async (employees) => {
    // Re-check just before running: if anyone's eligibility changed since the
    // lists were shown, the earlier confirmation and acknowledgement no longer
    // apply (the backend rejects a stale snapshot too).
    try {
      const fresh = await payrollApi.getPayrollEligibility(company, startDate, endDate);
      if ((fresh.data?.snapshot || '') !== eligibility.snapshot) {
        setEligibility(toEligibility(fresh.data));
        setAckPartial(false);
        setPeriodConfirmed(false);
        const notice = 'Employees or salary slips changed since you opened this page. Review the updated lists and confirm again.';
        if (step === 3) addToast(notice, 'warning');
        else setChangedNotice(notice);
        return;
      }
    } catch (err) {
      setChangedNotice(err.message || 'Could not re-check eligibility. Nothing was run.');
      return;
    }
    setChangedNotice('');
    setStep(2);
    try {
      const response = await onExecutePayroll(company, startDate, endDate, {
        eligibilitySnapshot: eligibility.snapshot,
        acknowledgedExcluded: eligibility.excluded.map((e) => e.name),
        ...(employees ? { employees } : {}),
      });
      if (response?.job) setJob(response.job);
      else { openNext.current = true; setReloads((n) => n + 1); }
    } catch (err) {
      setReloads((n) => n + 1); // back to step 1 with what the server has now
    }
  };

  // The page stays where it is, but shows what the server has now.
  const refresh = async () => {
    try {
      const fresh = toEligibility((await payrollApi.getPayrollEligibility(company, startDate, endDate)).data);
      if (fresh.snapshot !== eligibility.snapshot) { setAckPartial(false); setPeriodConfirmed(false); }
      setEligibility(fresh);
    } catch { /* the error of the refused change is already on screen */ }
  };

  // Every change answers with the complete period, so no figure is ever calculated here.
  const change = async (request) => {
    setBusy(true);
    try {
      const res = await request();
      const loaded = toEligibility(res.data);
      setEligibility(loaded);
      onRefresh?.();
      return { loaded, message: res.message };
    } catch (err) {
      await refresh();
      throw err;
    } finally {
      setBusy(false);
    }
  };

  const correct = async (row, request) => {
    try {
      const { loaded, message } = await change(request);
      const now = loaded.review?.rows.find((r) => r.employee === row.employee);
      if (now?.salary_slip) setFocus({ employee: now.employee, category: now.category });
      if (now?.category === 'held') addToast(`${message} Net pay is still negative, so it stays held.`, 'warning');
      else addToast(message, 'success');
    } catch (err) {
      addToast(err.message || 'Nothing was changed.', 'error');
    }
  };

  // One after the other: every answer carries the snapshot for the next request.
  const recalculateAll = async (employees) => {
    try {
      let { snapshot } = eligibility;
      for (const employee of employees) {
        const { loaded } = await change(() => payrollApi.recalculateEmployee(company, startDate, endDate, employee, snapshot));
        snapshot = loaded.snapshot;
      }
      addToast(`${people(employees.length)} recalculated. Review the new amounts.`, 'success');
    } catch (err) {
      addToast(err.message || 'The drafts could not be recalculated.', 'error');
      throw err;
    }
  };

  const submit = async (run, snapshot) => {
    let answer;
    try {
      answer = (await payrollApi.submitPayroll(run.payroll_entry, snapshot, true)).data;
    } catch (err) {
      await refresh();
      throw err;
    }
    setDialog(null);
    if (answer.job) { setJob(answer.job); setStep(2); return; }
    await refresh();
    onRefresh?.();
    setResult(answer.submission);
    setStep(4);
  };

  const periodLabel = `${monthNames[month]} ${year}`;
  const supplementaryRuns = new Set((payroll?.runs || []).filter((r) => r.run_type === 'Supplementary').map((r) => r.name));
  const submitting = job?.kind === 'submit';
  const submitted = eligibility.submissions.find((s) => s.name === result);
  const locked = busy || isActive(eligibility.job);
  const page = {
    company, startDate, endDate, periodLabel, payroll, snapshot: eligibility.snapshot, can: actions, busy, locked, submissions: eligibility.submissions,
    submit: (run) => setDialog({ kind: 'submit', run }),
    viewSubmissions: () => setDialog({ kind: 'submissions' }),
    recalculateAll: (employees) => recalculateAll(employees).catch(() => {}),
    // The server decides again. These only leave out buttons that could not work.
    canExclude: (r) => !!actions.exclude && !locked && ['ready', 'held', 'failed', 'not_prepared'].includes(r.category),
    canReinclude: (r) => !!actions.exclude && !locked && r.category === 'excluded' && !payroll?.submitted_count,
    canRecalculate: (r) => !!actions.prepare && !locked && ['ready', 'held', 'failed'].includes(r.category) &&
      !(r.category === 'failed' && mainCompleted) &&
      (!(r.category === 'failed' || supplementaryRuns.has(r.payroll_entry)) || !!actions.prepare_supplementary),
    exclude: (rows) => setDialog({ kind: 'exclude', rows, snapshot: eligibility.snapshot }),
    viewHistory: (row) => setDialog({ kind: 'history', row }),
    viewSlip: (row) => setDialog({ kind: 'slip', row }),
    viewLoan: (loan) => setDialog({ kind: 'loan', loan }),
    recalculate: (row) => correct(row, () => payrollApi.recalculateEmployee(company, startDate, endDate, row.employee, eligibility.snapshot)),
    reinclude: async (row) => {
      const ok = await confirmAction({
        title: `Re-include ${row.employee_name}`,
        message: payroll?.total_processed || row.salary_slip
          ? 'The employee is checked again and gets a new draft salary slip, calculated from the current records. The cancelled salary slip stays as a record. If net pay is still negative, the new draft is held.'
          : 'The employee is part of this payroll again and gets a draft salary slip together with the others.',
        confirmLabel: 'Re-include',
      });
      if (ok) await correct(row, () => payrollApi.reincludeEmployee(company, startDate, endDate, row.employee, eligibility.snapshot));
    },
  };

  const old = payroll?.old_payroll;
  const discardOldPayroll = async () => {
    const ok = await confirmAction({
      title: 'Discard Old Payroll',
      message: `${old.slips.length} salary slip${old.slips.length === 1 ? '' : 's'} made outside HR Operations (${company}, ${periodLabel}) will be cancelled${old.submitted ? `, ${old.submitted} of them submitted. Loan repayments booked with them are cancelled too, so the employees owe these amounts again` : ''}. They have no salary accounting entry and stay as cancelled records.`,
      confirmLabel: 'Discard Old Payroll',
    });
    if (!ok) return;
    try {
      addToast((await change(() => payrollApi.discardOldPayroll(company, startDate, endDate, eligibility.snapshot))).message, 'success');
      setStep(1);
    } catch (err) {
      addToast(err.message, 'error');
    }
  };
  const blockedNotice = (blockedBy || old) && !eligibility.loading && (
    <div data-testid="main-blocked" className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
      {old
        ? <p>{old.runs.length ? `Payroll ${old.runs.join(' and ')}` : `${old.slips.length} salary slip${old.slips.length === 1 ? '' : 's'}`} of this period {old.runs.length ? 'was not prepared in HR Operations' : 'made outside HR Operations'} and never reached accounting. Discard the old salary slips, then generate new drafts.</p>
        : <p>Payroll {blockedBy} of this period was not prepared in HR Operations and is not completed. No more salary slips can be prepared beside it. Finance has to complete or cancel it in Desk first.</p>}
      {old && actions.exclude && (!old.submitted || actions.submit) && <Button variant="secondary" size="sm" className="shrink-0" onClick={discardOldPayroll} disabled={locked}>Discard Old Payroll</Button>}
    </div>
  );

  const cancelJob = async () => {
    try {
      addToast((await payrollApi.cancelJob(company)).message, 'success');
    } catch (err) {
      addToast(err.message, 'error');
    }
    setReloads((n) => n + 1);
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-2xl sm:text-3xl font-heading font-bold text-brand-black dark:text-slate-50 tracking-tight">Run Monthly Payroll</h2>
          <p className="text-sm text-brand-grey">
            {actions.prepare === false ? 'Review of the monthly payroll. Read only.' : 'Prepare draft salary slips, review them, then submit the payroll officially.'}
          </p>
        </div>
        {actions.prepare !== false && (
          <Button variant="secondary" size="sm" onClick={() => setIsAssignStructureOpen(true)}>Assign Structure</Button>
        )}
      </div>

      {eligibility.testMode && (
        <p data-testid="test-mode" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">Payroll test mode is on: every past and future month can be submitted. Submissions still post real accounting entries. Switch it off before real salaries are paid.</p>
      )}

      {/* Step 1: Pre-run Verification */}
      {step === 1 && (
        <div className="glass-panel rounded-3xl p-6 sm:p-8 border space-y-6 max-w-5xl mx-auto">
          <div className="flex items-center gap-3 border-b border-gray-200 dark:border-slate-700 pb-4">
            <div className="p-3 rounded-2xl bg-gray-100 text-brand-red border border-gray-200 dark:bg-slate-800 dark:border-slate-700">
              <PlayCircle className="h-6 w-6" />
            </div>
            <div>
              <h3 className="text-lg font-bold text-brand-black dark:text-slate-50 flex flex-wrap items-center gap-2">
                <span>Period:</span>
                {setMonth && setYear ? (
                  <>
                    <select aria-label="Payroll month" value={month} onChange={(e) => setMonth(Number(e.target.value))} className="bg-transparent border border-gray-300 dark:border-slate-600 rounded-lg px-2 py-0.5 text-base font-bold">
                      {monthNames.slice(1).map((m, i) => <option key={m} value={i + 1}>{m}</option>)}
                    </select>
                    <select aria-label="Payroll year" value={year} onChange={(e) => setYear(Number(e.target.value))} className="bg-transparent border border-gray-300 dark:border-slate-600 rounded-lg px-2 py-0.5 text-base font-bold">
                      {[new Date().getFullYear() - 1, new Date().getFullYear(), new Date().getFullYear() + 1].map((y) => <option key={y} value={y}>{y}</option>)}
                    </select>
                  </>
                ) : <span>{monthNames[month]} {year}</span>}
              </h3>
              <p className="text-sm text-brand-grey">
                Company: <span className="text-gray-800 dark:text-slate-100 font-semibold">{company || 'Default'}</span> | Dates: <span className="text-gray-800 dark:text-slate-100 font-semibold">{startDate} to {endDate}</span>
              </p>
            </div>
          </div>

          <div className="space-y-3">
            <h4 className="text-sm font-bold text-brand-grey">
              What will happen:
            </h4>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
              <div className="p-3 rounded-xl bg-gray-50 dark:bg-slate-900/60 border border-gray-200 dark:border-slate-700 flex items-start gap-2.5">
                <Check className="h-4 w-4 text-emerald-600 shrink-0 mt-0.5" />
                <span className="text-gray-700 dark:text-slate-200">Finds everyone payable in {company || 'company'} for this period</span>
              </div>
              <div className="p-3 rounded-xl bg-gray-50 dark:bg-slate-900/60 border border-gray-200 dark:border-slate-700 flex items-start gap-2.5">
                <Check className="h-4 w-4 text-emerald-600 shrink-0 mt-0.5" />
                <span className="text-gray-700 dark:text-slate-200">Adds pending performance incentives & bonuses</span>
              </div>
              <div className="p-3 rounded-xl bg-gray-50 dark:bg-slate-900/60 border border-gray-200 dark:border-slate-700 flex items-start gap-2.5">
                <Check className="h-4 w-4 text-emerald-600 shrink-0 mt-0.5" />
                <span className="text-gray-700 dark:text-slate-200">Prepares draft salary slips for review. Nothing is submitted.</span>
              </div>
            </div>
          </div>

          {existing && (
            <div data-testid="existing-payroll" className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-900/60 p-4 text-sm">
              <div className="space-y-1">
                <Badge variant={STATUS_VARIANT[existing.status]}>{existing.status_label}</Badge>
                <p className="text-gray-700 dark:text-slate-200">
                  This period already has {existing.total_processed} salary slip{existing.total_processed === 1 ? '' : 's'}: {slipCounts(existing)}.
                </p>
              </div>
              <Button variant="secondary" icon={FileText} onClick={() => setStep(3)}>Review Salary Slips</Button>
            </div>
          )}

          <div data-testid="run-payroll-eligibility" className="space-y-3 text-sm">
            <h4 className="text-sm font-bold text-brand-grey">Who is included</h4>
            {eligibility.loading && <p className="text-brand-grey">Checking salary structures…</p>}
            {changedNotice && (
              <p role="alert" data-testid="eligibility-changed" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-amber-900">{changedNotice}</p>
            )}
            {eligibility.error && (
              <p role="alert" className="rounded-xl border border-rose-300 bg-rose-50 p-3 text-rose-800">{eligibility.error}</p>
            )}
            {!eligibility.loading && !eligibility.error && (
              <>
                {review && <EmployeeSelection review={review} page={page} />}
                {allExcluded && (
                  <p data-testid="all-excluded" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-amber-900">Every payable employee is excluded, so there is no payroll to prepare. Re-include an employee to continue.</p>
                )}
                {eligibility.excluded.length > 0 && (
                  <div role="alert" data-testid="run-payroll-readiness-warning" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-amber-900 space-y-2">
                    <p className="font-bold flex items-center gap-2">
                      <AlertCircle className="h-4 w-4 shrink-0" />
                      {noneAssigned
                        ? `Payroll can't run yet: none of the ${eligibility.excluded.length} employees has a usable salary structure.`
                        : `Missing structure: ${eligibility.excluded.length} employee${eligibility.excluded.length === 1 ? '' : 's'} without a usable salary structure will not get a salary slip.`}
                    </p>
                    <ul className="max-h-40 overflow-y-auto list-disc pl-5">
                      {eligibility.excluded.map((e) => <li key={e.name}>{e.employee_name} ({e.name}){e.reason ? ` — ${e.reason}` : ''}</li>)}
                    </ul>
                    {onOpenSalaryStructures && actions.prepare !== false && (
                      <button type="button" onClick={onOpenSalaryStructures} className="underline font-semibold">
                        Open Salary Structures to fix this
                      </button>
                    )}
                    {partial && toPrepare > 0 && actions.prepare && (
                      <label className="flex items-start gap-2 pt-1 cursor-pointer">
                        <input type="checkbox" data-testid="ack-excluded" checked={ackPartial} onChange={(e) => setAckPartial(e.target.checked)} className="mt-1" />
                        <span>I acknowledge that {people(eligibility.excluded.length).toLowerCase()} without a usable salary structure will not be paid in this run.</span>
                      </label>
                    )}
                  </div>
                )}
                {eligibility.notApplicable.length > 0 && (
                  <p className="text-xs text-brand-grey" data-testid="not-applicable">
                    Not payable this period ({eligibility.notApplicable.length}): {eligibility.notApplicable.map((e) => `${e.employee_name} (${e.reason})`).join('; ')}
                  </p>
                )}
                {otherJob && (
                  <p data-testid="other-job" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-amber-900">Payroll for {otherJob.start_date} to {otherJob.end_date} is being prepared for this company. Wait for it to finish.</p>
                )}
                {blockedNotice}
                {toPrepare > 0 && actions.prepare && !otherJob && !blockedBy && (
                  <label className="flex items-start gap-2 cursor-pointer rounded-xl border border-gray-200 dark:border-slate-700 p-3">
                    <input type="checkbox" data-testid="confirm-period" checked={periodConfirmed} onChange={(e) => setPeriodConfirmed(e.target.checked)} className="mt-1" />
                    <span>I confirm the payroll period is <strong>{monthNames[month]} {year}</strong> ({startDate} to {endDate}).</span>
                  </label>
                )}
              </>
            )}
          </div>

          {actions.prepare !== false && !mainCompleted && (
            <div className="pt-4 border-t border-gray-200 dark:border-slate-700 flex items-center justify-end">
              <Button size="lg" variant="primary" icon={PlayCircle} onClick={() => handleStartPayroll()} disabled={!canStart}>
                {toPrepare > 0 ? `Generate Drafts for ${people(toPrepare)}` : 'Generate Drafts'}
              </Button>
            </div>
          )}
        </div>
      )}

      {/* Step 2: Processing */}
      {step === 2 && (
        <div className="glass-panel rounded-3xl p-8 sm:p-12 border text-center space-y-6 max-w-2xl mx-auto">
          <div className="w-16 h-16 mx-auto rounded-full border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-900/60 flex items-center justify-center text-brand-red">
            {progress?.no_worker ? <Clock className="h-7 w-7" /> : <RefreshCw className="h-7 w-7 animate-spin motion-reduce:animate-none" />}
          </div>
          <div className="space-y-2">
            <h3 className="text-xl font-bold text-brand-black dark:text-slate-50">{progress?.no_worker ? `Payroll for ${periodLabel} is waiting` : `${submitting ? 'Submitting' : 'Preparing'} payroll for ${periodLabel}`}</h3>
            <p className="text-sm text-brand-grey">{submitting
              ? 'Salary slips, loan repayments and accounting entries are saved together at the end. If anything fails, nothing is saved.'
              : 'Earnings, deductions and loan instalments are calculated, then all draft salary slips are saved together.'}</p>
          </div>
          {job && progress && (
            <div data-testid="payroll-progress" role="status" className="space-y-3 text-sm text-gray-700 dark:text-slate-200">
              {progress.total > 0 && (
                <div className="flex items-center gap-3">
                  <div role="progressbar" aria-label="Employees calculated" aria-valuemin={0} aria-valuemax={progress.total} aria-valuenow={progress.done || 0} className="h-3 flex-1 overflow-hidden rounded-full bg-gray-200 dark:bg-slate-700">
                    <div className="h-full rounded-full bg-accent transition-all" style={{ width: `${(100 * (progress.done || 0)) / progress.total}%` }} />
                  </div>
                  <span className="font-bold tabular-nums">{Math.floor((100 * (progress.done || 0)) / progress.total)}%</span>
                </div>
              )}
              <p>{progress.stage}{progress.total ? `: ${progress.done} of ${progress.total} employees` : ''}</p>
              <p className="text-brand-grey">This runs in the background. You can leave this page and come back.</p>
              {progress.status === 'queued' && (submitting ? actions.submit : actions.prepare) && <Button variant="secondary" size="sm" onClick={cancelJob}>Cancel Waiting Run</Button>}
            </div>
          )}
        </div>
      )}

      {/* Step 3: Review */}
      {step === 3 && blockedNotice}
      {step === 3 && review && payroll && (
        <PayrollReview review={review} page={page} focus={focus} onBack={() => setReloads((n) => n + 1)} onViewSalarySlips={onViewSalarySlips} />
      )}

      {step === 4 && submitted && review && (
        <SubmissionResult submission={submitted} page={page} pending={review.pending.filter((r) => r.can_select).length} onNotify={addToast}
          onViewSlips={() => { setFocus({ category: 'submitted' }); setStep(3); }} onViewExcluded={() => { setFocus({ category: 'excluded' }); setStep(3); }}
          onPending={() => { setStep(3); setTimeout(() => pendingList.current?.scrollIntoView?.({ block: 'start' }), 0); }} onHistory={page.viewSubmissions} onOverview={() => setReloads((n) => n + 1)} />
      )}

      <div ref={pendingList}>
      {!eligibility.loading && review && (step === 3 || (step === 1 && mainCompleted)) && (
        <PendingEmployees rows={review.pending} page={page} onGenerate={(employees) => handleStartPayroll(employees)} />
      )}
      </div>

      {dialog?.kind === 'exclude' && (
        <ExclusionDialog rows={dialog.rows} company={company} periodLabel={periodLabel} payroll={payroll} reasons={eligibility.reasons} onClose={() => setDialog(null)}
          onConfirm={async (reason, remarks) => {
            const { message } = await change(() => payrollApi.excludeEmployees(company, startDate, endDate, dialog.rows.map((r) => r.employee), reason, remarks, dialog.snapshot));
            setDialog(null);
            addToast(message, 'success');
          }} />
      )}
      {dialog?.kind === 'history' && <HistoryDialog row={dialog.row} company={company} startDate={startDate} endDate={endDate} payroll={payroll} onClose={() => setDialog(null)} />}
      {dialog?.kind === 'slip' && <SlipPreviewDialog slip={dialog.row} onClose={() => setDialog(null)} />}
      {dialog?.kind === 'submissions' && <SubmissionHistoryDialog submissions={eligibility.submissions} payroll={payroll} onOpen={(name) => { setDialog(null); setResult(name); setStep(4); }} onClose={() => setDialog(null)} />}
      {dialog?.kind === 'submit' && (
        <SubmitDialog run={dialog.run} periodLabel={periodLabel} onSubmit={(snapshot) => submit(dialog.run, snapshot)} onRecalculate={recalculateAll} onClose={() => setDialog(null)}
          onReview={(employee) => { setDialog(null); setFocus({ employee, category: 'ready' }); }} />
      )}
      {dialog?.kind === 'loan' && <LoanDetailModal loanId={dialog.loan} onClose={() => setDialog(null)} />}

      <AssignSalaryStructureModal
        isOpen={isAssignStructureOpen}
        onClose={() => setIsAssignStructureOpen(false)}
        company={company}
        onSuccess={() => { onRefresh?.(); setReloads((n) => n + 1); }}
      />
    </div>
  );
}
