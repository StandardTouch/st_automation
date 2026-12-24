import React, { useEffect, useRef, useState } from 'react';
import { UserCheck } from 'lucide-react';
import { Modal } from '../../components/common/Modal';
import { Button } from '../../components/common/Button';
import { recruitmentApi } from '../../api/recruitmentApi';

// Asks how to onboard an accepted candidate. Every automatic step starts ticked; HR can untick any.
// onConfirm receives { assign_leaves, create_user, assign_department, leave_policy } and may return a promise.
export function OnboardDialog({ isOpen, onClose, onConfirm, applicantId, offerName, candidateName }) {
  const [options, setOptions] = useState(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [assignLeaves, setAssignLeaves] = useState(true);
  const [createUser, setCreateUser] = useState(true);
  const [assignDepartment, setAssignDepartment] = useState(true);
  const [leavePolicy, setLeavePolicy] = useState('');
  const [busy, setBusy] = useState(false);
  const sentRef = useRef(false);

  // Fresh, all-ticked state each time it opens, for whichever candidate it opens for.
  useEffect(() => {
    if (!isOpen) return undefined;
    let cancelled = false;
    setOptions(null);
    setLoadFailed(false);
    setAssignLeaves(true);
    setCreateUser(true);
    setAssignDepartment(true);
    setLeavePolicy('');
    setBusy(false);
    sentRef.current = false;
    recruitmentApi.getOnboardingOptions(applicantId, offerName)
      .then((res) => {
        if (cancelled) return;
        setOptions(res.data || {});
        setLeavePolicy(res.data?.default_leave_policy || '');
      })
      .catch(() => { if (!cancelled) setLoadFailed(true); });
    return () => { cancelled = true; };
  }, [isOpen, applicantId, offerName]);

  const confirm = async () => {
    if (sentRef.current) return;
    sentRef.current = true;
    setBusy(true);
    try {
      await onConfirm({
        assign_leaves: assignLeaves,
        create_user: createUser,
        assign_department: assignDepartment,
        leave_policy: assignLeaves ? leavePolicy || undefined : undefined,
      });
    } finally {
      sentRef.current = false;
      setBusy(false);
    }
  };

  const policies = options?.leave_policies || [];
  const department = options?.department;
  const row = 'flex items-start gap-3 p-3 rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50/60 dark:bg-slate-900/40';

  return (
    <Modal isOpen={isOpen} onClose={busy ? () => {} : onClose} title="Onboard as employee" subtitle={candidateName} maxWidth="max-w-lg">
      <div className="space-y-3">
        <p className="text-sm text-gray-600 dark:text-slate-300">
          This creates the employee record and starts onboarding. These steps are on by default; untick any you do not want.
        </p>

        <label className={row}>
          <input type="checkbox" className="mt-1" checked={assignLeaves} onChange={(e) => setAssignLeaves(e.target.checked)} />
          <span className="flex-1 min-w-0">
            <span className="block text-sm font-bold text-gray-900 dark:text-slate-50">Assign leaves</span>
            <span className="block text-xs text-gray-500 dark:text-slate-400">Gives the employee a leave policy from their joining date.</span>
            {assignLeaves && (
              policies.length > 0 ? (
                <select
                  aria-label="Leave policy"
                  value={leavePolicy}
                  onChange={(e) => setLeavePolicy(e.target.value)}
                  className="mt-2 w-full bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-sm text-gray-900 dark:text-slate-50"
                >
                  {policies.map((p) => <option key={p} value={p}>{p}</option>)}
                </select>
              ) : options ? (
                <span className="block mt-2 text-xs font-semibold text-amber-700 dark:text-amber-300">No leave policy exists yet, so no leaves will be assigned.</span>
              ) : null
            )}
          </span>
        </label>

        <label className={row}>
          <input type="checkbox" className="mt-1" checked={createUser} onChange={(e) => setCreateUser(e.target.checked)} />
          <span className="flex-1 min-w-0">
            <span className="block text-sm font-bold text-gray-900 dark:text-slate-50">Create a user account</span>
            <span className="block text-xs text-gray-500 dark:text-slate-400 break-all">
              {options?.user_exists
                ? `A user for ${options.email} already exists. It will be linked to the employee.`
                : `Creates a login${options?.email ? ` for ${options.email}` : ''} and links it to the employee. No email is sent.`}
            </span>
          </span>
        </label>

        <label className={row}>
          <input type="checkbox" className="mt-1" checked={assignDepartment} onChange={(e) => setAssignDepartment(e.target.checked)} />
          <span className="flex-1 min-w-0">
            <span className="block text-sm font-bold text-gray-900 dark:text-slate-50">Assign the department</span>
            <span className="block text-xs text-gray-500 dark:text-slate-400">
              {options ? (department ? `Uses the job opening's department: ${department}.` : 'The job opening has no department, so none will be set.') : 'Uses the job opening\'s department.'}
            </span>
          </span>
        </label>

        {loadFailed && <p className="text-xs text-amber-700 dark:text-amber-300">Could not load the details above. You can still continue; the defaults will apply.</p>}

        <div className="flex items-center justify-end gap-3 pt-2">
          <Button variant="ghost" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button variant="primary" icon={UserCheck} isLoading={busy} disabled={busy} onClick={confirm}>
            {busy ? 'Onboarding...' : 'Onboard employee'}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
