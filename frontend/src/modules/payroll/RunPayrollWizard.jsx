import React, { useState, useEffect, useRef } from 'react';
import { 
  PlayCircle, CheckCircle2, AlertCircle, ArrowLeft,
  FileText, RefreshCw, Check
} from 'lucide-react';
import { AssignSalaryStructureModal } from './AssignSalaryStructureModal';
import { Button } from '../../components/common/Button';
import { Badge } from '../../components/common/Badge';
import { money } from './money';
import { payrollApi } from '../../api/payrollApi';

const NO_ELIGIBILITY = { loading: false, error: '', eligible: [], excluded: [], notApplicable: [], pending: [], payroll: null, job: null, snapshot: '' };

const isActive = (job) => job?.status === 'queued' || job?.status === 'running';

// One reading of the eligibility response, used for the first load and the re-check.
const toEligibility = (data = {}) => ({
  ...NO_ELIGIBILITY,
  eligible: data.eligible || [],
  excluded: data.excluded || [],
  notApplicable: data.not_applicable || [],
  pending: data.pending || (data.eligible || []).map((e) => e.name),
  job: data.job || null,
  payroll: data.payroll || null,
  snapshot: data.snapshot || '',
});

const STATUS_VARIANT = {
  Draft: 'warning', Submitted: 'success', Cancelled: 'default', Held: 'danger',
  drafts_generated: 'warning', processing: 'info', payroll_completed: 'success', payment_completed: 'success',
  requires_attention: 'danger', failed: 'danger',
};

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
  const [showIncluded, setShowIncluded] = useState(false);
  const [job, setJob] = useState(null); // a long run continues in the background on the server
  const [step, setStep] = useState(1); // 1: Ready to run, 2: Running, 3: Review
  const [progress, setProgress] = useState(null);
  const [result, setResult] = useState(null);
  const [activeReportTab, setActiveReportTab] = useState('success');
  const [isAssignStructureOpen, setIsAssignStructureOpen] = useState(false);

  const startDate = `${year}-${String(month).padStart(2, '0')}-01`;
  const lastDay = new Date(year, month, 0).getDate();
  const endDate = `${year}-${String(month).padStart(2, '0')}-${lastDay}`;

  useEffect(() => {
    if (!company) return undefined; // wait for the company so the first request is scoped
    let cancelled = false;
    setEligibility({ ...NO_ELIGIBILITY, loading: true });
    setStep(1); // a review of another company or period must not stay on screen
    setResult(null);
    setJob(null);
    setChangedNotice('');
    setAckPartial(false);
    setPeriodConfirmed(false);
    payrollApi.getPayrollEligibility(company, startDate, endDate)
      .then((res) => {
        if (cancelled) return;
        const loaded = toEligibility(res.data);
        setEligibility(loaded);
        const last = loaded.job?.start_date === startDate ? loaded.job : null;
        if (isActive(last)) { // started earlier, here or by someone else
          setJob(last);
          setStep(2);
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
          if (data?.job?.id === job.id && data.result) {
            openReview(data.result);
            onRefresh?.();
          } else {
            setReloads((n) => n + 1); // failed: step 1 shows the reason
          }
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
  const formatCurrency = (amount) => money(amount, result || undefined);
  const noneAssigned = !eligibility.loading && !eligibility.error && eligibility.eligible.length === 0;
  const partial = !eligibility.loading && eligibility.eligible.length > 0 && eligibility.excluded.length > 0;
  const existing = eligibility.payroll?.total_processed > 0 ? eligibility.payroll : null;
  const canStart = !eligibility.loading && !eligibility.error && eligibility.pending.length > 0 && !otherJob &&
    periodConfirmed && (eligibility.excluded.length === 0 || ackPartial);

  const monthNames = [
    '', 'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December'
  ];

  const handleStartPayroll = async () => {
    if (starting.current) return;
    starting.current = true;
    try {
      await startPayroll();
    } finally {
      starting.current = false;
    }
  };

  const startPayroll = async () => {
    // Re-check just before running: if anyone's eligibility changed since the
    // lists were shown, the earlier confirmation and acknowledgement no longer
    // apply (the backend rejects a stale snapshot too).
    try {
      const fresh = await payrollApi.getPayrollEligibility(company, startDate, endDate);
      if ((fresh.data?.snapshot || '') !== eligibility.snapshot) {
        setEligibility(toEligibility(fresh.data));
        setAckPartial(false);
        setPeriodConfirmed(false);
        setChangedNotice('Employees or salary slips changed since you opened this page. Review the updated lists and confirm again.');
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
      });
      if (response?.job) setJob(response.job);
      else openReview(response);
    } catch (err) {
      setReloads((n) => n + 1); // back to step 1 with what the server has now
    }
  };

  const openReview = (payroll) => {
    setResult(payroll);
    setActiveReportTab('success');
    setStep(3);
  };

  const rows = result?.rows || result?.successful || [];
  const tableRows = activeReportTab === 'cancelled' ? result?.cancelled || [] : rows;

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-2xl sm:text-3xl font-heading font-bold text-brand-black dark:text-slate-50 tracking-tight">Run Monthly Payroll</h2>
          <p className="text-sm text-brand-grey">
            Prepare draft salary slips, then review them before official submission.
          </p>
        </div>
        <Button
          variant="secondary"
          size="sm"
          onClick={() => setIsAssignStructureOpen(true)}
        >
          Assign Structure
        </Button>
      </div>

      {/* Step 1: Pre-run Verification */}
      {step === 1 && (
        <div className="glass-panel rounded-3xl p-6 sm:p-8 border space-y-6 max-w-3xl mx-auto">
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
              <Button variant="secondary" icon={FileText} onClick={() => openReview(existing)}>Review Salary Slips</Button>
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
                {eligibility.eligible.length > 0 && (
                <div className="rounded-xl border border-emerald-300 bg-emerald-50 p-3 text-emerald-900">
                  <button type="button" onClick={() => setShowIncluded((v) => !v)} aria-expanded={showIncluded} className="font-bold underline-offset-2 hover:underline py-2 -my-2">
                    Included: {eligibility.eligible.length} employee{eligibility.eligible.length === 1 ? '' : 's'}
                  </button>
                  {existing && (
                    <p data-testid="pending-count">
                      {eligibility.eligible.length - eligibility.pending.length} already {eligibility.eligible.length - eligibility.pending.length === 1 ? 'has' : 'have'} a salary slip. {eligibility.pending.length} still to prepare.
                    </p>
                  )}
                  {showIncluded && (
                    <ul className="mt-2 max-h-40 overflow-y-auto list-disc pl-5">
                      {eligibility.eligible.map((e) => <li key={e.name}>{e.employee_name} ({e.name}){e.salary_slip ? ` — ${e.state}, ${e.salary_slip}` : ''}</li>)}
                    </ul>
                  )}
                </div>
                )}
                {eligibility.excluded.length > 0 && (
                  <div role="alert" data-testid="run-payroll-readiness-warning" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-amber-900 space-y-2">
                    <p className="font-bold flex items-center gap-2">
                      <AlertCircle className="h-4 w-4 shrink-0" />
                      {noneAssigned
                        ? `Payroll can't run yet: none of the ${eligibility.excluded.length} employees has a usable salary structure.`
                        : `Excluded: ${eligibility.excluded.length} employee${eligibility.excluded.length === 1 ? '' : 's'} without a usable salary structure will not get a salary slip.`}
                    </p>
                    <ul className="max-h-40 overflow-y-auto list-disc pl-5">
                      {eligibility.excluded.map((e) => <li key={e.name}>{e.employee_name} ({e.name}){e.reason ? ` — ${e.reason}` : ''}</li>)}
                    </ul>
                    {onOpenSalaryStructures && (
                      <button type="button" onClick={onOpenSalaryStructures} className="underline font-semibold">
                        Open Salary Structures to fix this
                      </button>
                    )}
                    {partial && (
                      <label className="flex items-start gap-2 pt-1 cursor-pointer">
                        <input type="checkbox" data-testid="ack-excluded" checked={ackPartial} onChange={(e) => setAckPartial(e.target.checked)} className="mt-1" />
                        <span>I acknowledge that these {eligibility.excluded.length} employees are excluded from this run.</span>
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
                {eligibility.pending.length > 0 && !otherJob && (
                  <label className="flex items-start gap-2 cursor-pointer rounded-xl border border-gray-200 dark:border-slate-700 p-3">
                    <input type="checkbox" data-testid="confirm-period" checked={periodConfirmed} onChange={(e) => setPeriodConfirmed(e.target.checked)} className="mt-1" />
                    <span>I confirm the payroll period is <strong>{monthNames[month]} {year}</strong> ({startDate} to {endDate}).</span>
                  </label>
                )}
              </>
            )}
          </div>

          <div className="pt-4 border-t border-gray-200 dark:border-slate-700 flex items-center justify-end">
            <Button
              size="lg"
              variant="primary"
              icon={PlayCircle}
              onClick={handleStartPayroll}
              disabled={!canStart}
            >
              {existing && eligibility.pending.length > 0
                ? `Prepare ${eligibility.pending.length} Remaining Employee${eligibility.pending.length === 1 ? '' : 's'}`
                : 'Start Payroll Processing'}
            </Button>
          </div>
        </div>
      )}

      {/* Step 2: Processing Live Loader */}
      {step === 2 && (
        <div className="glass-panel rounded-3xl p-12 border text-center space-y-6 max-w-2xl mx-auto">
          <div className="relative w-16 h-16 mx-auto">
            <div className="absolute inset-0 rounded-full border-4 border-brand-red/20 animate-ping" />
            <div className="relative w-16 h-16 rounded-full border-4 border-brand-red border-t-transparent animate-spin flex items-center justify-center">
              <RefreshCw className="h-6 w-6 text-brand-red animate-spin" />
            </div>
          </div>

          <div className="space-y-2">
            <h3 className="text-xl font-bold text-brand-black dark:text-slate-50">Preparing Payroll for {monthNames[month]} {year}...</h3>
            <p className="text-sm text-brand-grey">
              Calculating earnings, deductions and loan instalments, and preparing draft salary slips...
            </p>
            {job && progress && (
              <div data-testid="payroll-progress" role="status" className="space-y-2 pt-2 text-sm text-brand-grey">
                <div role="progressbar" aria-label="Employees calculated" aria-valuemin={0} aria-valuemax={progress.total || 0} aria-valuenow={progress.done || 0} className="h-2 w-full overflow-hidden rounded-full bg-gray-200 dark:bg-slate-700">
                  <div className="h-full bg-brand-red transition-all" style={{ width: `${progress.total ? (100 * progress.done) / progress.total : 0}%` }} />
                </div>
                <p>{progress.stage}{progress.total ? `: ${progress.done} of ${progress.total} employees` : ''}</p>
                <p>This runs in the background. You can leave this page and come back.</p>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Step 3: Complete Report */}
      {step === 3 && result && (
        <div className="space-y-6">
          {/* Summary Banner */}
          <div className="glass-panel rounded-3xl p-6 sm:p-8 border border-emerald-200 bg-emerald-50 space-y-6">
            <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
              <div className="flex items-center gap-3">
                <div className="p-3 rounded-2xl bg-emerald-100 text-emerald-600 border border-emerald-200">
                  <CheckCircle2 className="h-6 w-6" />
                </div>
                <div>
                  <h3 className="text-xl font-heading font-bold text-brand-black dark:text-slate-50 flex flex-wrap items-center gap-2">
                    <span>Payroll for {monthNames[month]} {year}</span>
                    {result.status_label && <span data-testid="payroll-status"><Badge variant={STATUS_VARIANT[result.status]}>{result.status_label}</Badge></span>}
                  </h3>
                  <p data-testid="payroll-counts" className="text-sm text-emerald-800">
                    {result.total_processed} salary slip{result.total_processed === 1 ? '' : 's'}: {slipCounts(result)}.
                    {result.draft_count > 0 && ' Draft amounts are provisional until official submission.'}
                    {result.pending_count > 0 && ` ${result.pending_count} employee${result.pending_count === 1 ? '' : 's'} still without one.`}
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <Button variant="secondary" icon={ArrowLeft} onClick={() => setReloads((n) => n + 1)}>Back</Button>
                <Button variant="secondary" icon={FileText} onClick={onViewSalarySlips}>View Salary Slips</Button>
                {result.draft_count > 0 && (
                  <Button variant="primary" icon={CheckCircle2} disabled aria-describedby="submission-reason">Submit Official Payroll</Button>
                )}
              </div>
            </div>
            {result.draft_count > 0 && result.submission?.reason && (
              <p id="submission-reason" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">{result.submission.reason}</p>
            )}

            {/* Metric Breakdown Grid */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 pt-2">
              <div className="p-4 rounded-2xl bg-gray-50 dark:bg-slate-900/70 border border-gray-200 dark:border-slate-700">
                <span className="text-sm font-bold text-brand-grey block ">Total Gross Payout</span>
                <span className="text-xl font-heading font-bold text-brand-black dark:text-slate-50 mt-1 block">
                  {formatCurrency(result.total_gross)}
                </span>
              </div>

              <div className="p-4 rounded-2xl bg-gray-50 dark:bg-slate-900/70 border border-gray-200 dark:border-slate-700">
                <span className="text-sm font-bold text-brand-grey block ">Total deductions</span>
                <span className="text-xl font-heading font-bold text-rose-600 mt-1 block">
                  {formatCurrency(result.total_deductions)}
                </span>
              </div>

              <div className="p-4 rounded-2xl bg-gray-50 dark:bg-slate-900/70 border border-gray-200 dark:border-slate-700">
                <span className="text-sm font-bold text-brand-grey block ">Net Payout Amount{result.held_count > 0 ? ` (excl. ${result.held_count} held)` : ''}</span>
                <span className="text-xl font-heading font-bold text-emerald-600 mt-1 block">
                  {formatCurrency(result.total_net_payout)}
                </span>
              </div>
            </div>
          </div>

          {/* Zero Payout Warning Banner */}
          {result.total_processed > 0 && !result.held_count && result.total_net_payout === 0 && (
            <div className="flex items-start gap-3 p-4 bg-amber-50 border border-amber-300 rounded-2xl">
              <span className="text-2xl">⚠️</span>
              <div>
                <p className="text-sm font-bold text-amber-800">All salary slips are {formatCurrency(0)}</p>
                <p className="text-sm text-amber-700 mt-0.5">
                  Your employees do not have a <strong>Salary Structure</strong> assigned, so there is nothing to pay.
                  Click <strong>"Assign Structure"</strong> at the top right, assign a structure, then re-run payroll.
                </p>
              </div>
            </div>
          )}

          {result.runs?.length > 0 && (
            <div data-testid="payroll-runs" className="glass-panel rounded-2xl border p-5 space-y-2 text-sm">
              <h4 className="font-bold text-brand-grey">Payroll runs</h4>
              <ul className="divide-y divide-gray-200 dark:divide-slate-700">
                {result.runs.map((run) => (
                  <li key={run.name} className="flex flex-wrap items-center justify-between gap-2 py-2">
                    <span className="text-brand-black dark:text-slate-50"><strong>{run.name}</strong> · {run.run_type} · {slipCounts(run)}</span>
                    <Badge variant={STATUS_VARIANT[run.status]}>{run.status_label}</Badge>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* Detailed Employee Table */}
          <div className="glass-panel rounded-2xl border p-5 space-y-4">
            <div className="flex items-center justify-between border-b border-gray-200 dark:border-slate-700 pb-3">
              <div className="flex items-center gap-2">
                <button
                  onClick={() => setActiveReportTab('success')}
                  className={`px-3 py-1.5 rounded-xl text-sm font-bold transition-all ${
                    activeReportTab === 'success' ? 'bg-accent text-white' : 'text-brand-grey hover:text-brand-black dark:text-slate-50'
                  }`}
                >
                  Salary slips ({rows.length})
                </button>
                {result.cancelled?.length > 0 && (
                  <button
                    onClick={() => setActiveReportTab('cancelled')}
                    className={`px-3 py-1.5 rounded-xl text-sm font-bold transition-all ${
                      activeReportTab === 'cancelled' ? 'bg-accent text-white' : 'text-brand-grey hover:text-brand-black dark:text-slate-50'
                    }`}
                  >
                    Cancelled ({result.cancelled.length})
                  </button>
                )}
                {result.failed?.length > 0 && (
                  <button
                    onClick={() => setActiveReportTab('failed')}
                    className={`px-3 py-1.5 rounded-xl text-sm font-bold transition-all ${
                      activeReportTab === 'failed' ? 'bg-rose-600 text-white' : 'text-rose-600 hover:text-brand-black dark:text-slate-50'
                    }`}
                  >
                    Action Needed ({result.failed.length})
                  </button>
                )}
              </div>
            </div>

            {/* List Table */}
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-gray-200 dark:border-slate-700 text-brand-grey font-bold">
                    <th className="pb-3">Employee</th>
                    <th className="pb-3">Gross Pay</th>
                    <th className="pb-3">Deductions</th>
                    <th className="pb-3">Net Payout</th>
                    <th className="pb-3 text-right">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-200 font-medium">
                  {activeReportTab !== 'failed' ? (
                    tableRows.map((row) => (
                      <tr key={row.salary_slip} className="hover:bg-gray-50 dark:hover:bg-slate-700/50 dark:bg-slate-900">
                        <td className="py-3 text-brand-black dark:text-slate-50 font-bold">
                          {row.employee_name} ({row.employee})
                          {row.issue && <span className="block text-xs font-medium text-rose-600">{row.issue}{row.held ? '. Stays in Draft until fixed.' : ''}</span>}
                        </td>
                        <td className="py-3 text-gray-700 dark:text-slate-200">{formatCurrency(row.gross_pay)}</td>
                        <td className="py-3 text-rose-600">{formatCurrency(row.total_deduction)}</td>
                        <td className="py-3 text-emerald-600 font-bold">{formatCurrency(row.net_pay)}</td>
                        <td className="py-3 text-right">
                          <Badge variant={STATUS_VARIANT[row.held ? 'Held' : row.status]}>{row.held ? 'Held' : row.status}</Badge>
                        </td>
                      </tr>
                    ))
                  ) : (
                    result.failed?.map((row, idx) => (
                      <tr key={idx} className="hover:bg-gray-50 dark:hover:bg-slate-700/50 dark:bg-slate-900">
                        <td className="py-3 text-brand-black dark:text-slate-50 font-bold">{row.employee_name || row.employee}</td>
                        <td colSpan={3} className="py-3 text-rose-600">{row.error}</td>
                        <td className="py-3 text-right">
                          <Badge variant="danger">Error</Badge>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      <AssignSalaryStructureModal
        isOpen={isAssignStructureOpen}
        onClose={() => setIsAssignStructureOpen(false)}
        company={company}
        onSuccess={() => { onRefresh?.(); setReloads((n) => n + 1); }}
      />
    </div>
  );
}
