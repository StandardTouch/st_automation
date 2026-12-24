import React, { useEffect, useRef, useState } from 'react';
import { CheckCircle, FileText, X } from 'lucide-react';
import { Modal } from '../../components/common/Modal';
import { Button } from '../../components/common/Button';

export const CONTRACT_TYPES = /\.(pdf|doc|docx|png|jpe?g)$/i;
export const CONTRACT_MAX_BYTES = 10 * 1024 * 1024;

// Marks an offer as accepted. The signed contract is optional: HR can attach it now or add it later from the profile.
// onConfirm(file | null) does the upload and the update, and throws to keep the dialog open.
export function AcceptOfferDialog({ isOpen, onClose, onConfirm, candidateName }) {
  const [file, setFile] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const sentRef = useRef(false);

  useEffect(() => {
    if (isOpen) { setFile(null); setError(''); setBusy(false); sentRef.current = false; }
  }, [isOpen, candidateName]);

  const pick = (e) => {
    const f = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!f) return;
    if (!CONTRACT_TYPES.test(f.name)) { setFile(null); setError('Use a PDF, Word document or image.'); return; }
    if (f.size > CONTRACT_MAX_BYTES) { setFile(null); setError('The file must be 10MB or smaller.'); return; }
    setError('');
    setFile(f);
  };

  const confirm = async () => {
    if (sentRef.current) return;
    sentRef.current = true;
    setBusy(true);
    setError('');
    try {
      await onConfirm(file);
    } catch (err) {
      setError(err.message || 'Could not mark the offer as accepted.');
      sentRef.current = false;
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal isOpen={isOpen} onClose={busy ? () => {} : onClose} title="Mark offer as accepted" subtitle={candidateName} maxWidth="max-w-lg">
      <div className="space-y-4">
        <p className="text-sm text-gray-600 dark:text-slate-300">
          Confirm that {candidateName || 'the candidate'} has accepted the offer. They move to Offer Accepted, where you can onboard them.
        </p>

        <div className="space-y-2">
          <span className="block text-sm font-bold text-gray-900 dark:text-slate-50">
            Signed contract <span className="text-xs font-semibold text-gray-400 dark:text-slate-500">Optional</span>
          </span>
          {file ? (
            <div className="flex items-center justify-between gap-2 rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-900 p-2.5">
              <span className="flex items-center gap-2 min-w-0 text-sm text-gray-900 dark:text-slate-100">
                <FileText className="h-4 w-4 text-brand-red shrink-0" />
                <span className="truncate" data-testid="accept-file-name">{file.name}</span>
              </span>
              <button type="button" aria-label="Remove file" disabled={busy} onClick={() => setFile(null)} className="shrink-0 p-1 rounded-lg text-gray-500 hover:text-rose-600">
                <X className="h-4 w-4" />
              </button>
            </div>
          ) : (
            <label className="block text-center text-sm font-semibold rounded-xl border border-dashed border-gray-300 dark:border-slate-600 px-3 py-4 cursor-pointer text-gray-600 dark:text-slate-300 hover:bg-gray-50 dark:hover:bg-slate-700/40">
              Choose the signed contract (PDF, Word or image)
              <input type="file" accept=".pdf,.doc,.docx,.png,.jpg,.jpeg" className="hidden" disabled={busy} onChange={pick} />
            </label>
          )}
          <p className="text-xs text-gray-500 dark:text-slate-400">You can also add it later from the candidate's profile.</p>
          {error && <p role="alert" className="text-xs font-semibold text-rose-600 dark:text-rose-300">{error}</p>}
        </div>

        <div className="flex items-center justify-end gap-3 pt-1">
          <Button variant="ghost" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button variant="primary" icon={CheckCircle} isLoading={busy} disabled={busy} onClick={confirm}>
            {busy ? 'Saving...' : file ? 'Mark accepted and save contract' : 'Mark accepted'}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
