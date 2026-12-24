import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import { renderWithToast } from './helpers.jsx';
import { ToastProvider } from '../../src/components/common/Toast';

const callApi = vi.fn();
vi.mock('../../src/api/client', async (orig) => ({ ...(await orig()), callApi: (...a) => callApi(...a) }));
vi.mock('../../src/api/recruitmentApi', () => ({
  recruitmentApi: {
    getApplicantNotes: vi.fn().mockResolvedValue({ data: [] }),
    getApplicantEmails: vi.fn().mockResolvedValue({ data: [] }),
    getApplicantInterviews: vi.fn().mockResolvedValue({ data: [] }),
    getRejectionEmailPreview: vi.fn().mockResolvedValue({ data: { to: 'c@x.com', subject: 'S', body: 'B' } }),
  },
}));
vi.mock('../../src/components/EmployeeSelect', () => ({ default: () => null }));

import { ApplicantDetailModal } from '../../src/modules/recruitment/ApplicantDetailModal';

const mk = (name, applicant_name) => ({
  name, applicant_name, email_id: `${name}@x.com`, phone_number: '1', job_title: 'J',
  resume_attachment: '/files/r.pdf', stage: 'Open', status: 'Open', pipeline_stage: 'applied',
});
const A = mk('A1', 'Cand One');
const B = mk('B2', 'Cand Two');
const modal = (applicant, isOpen = true) => (
  <ToastProvider><ApplicantDetailModal isOpen={isOpen} onClose={() => {}} applicant={applicant} onDecision={vi.fn()} /></ToastProvider>
);
const notesBox = () => screen.getByPlaceholderText('Add any internal decision notes...');
const openReject = async () => { fireEvent.click(await screen.findByRole('button', { name: 'Reject' })); await screen.findByPlaceholderText('Add any internal decision notes...'); };

beforeEach(() => callApi.mockReset().mockResolvedValue({ data: [] }));

describe('decision notes do not leak between candidates', () => {
  it('cancel clears the typed note', async () => {
    renderWithToast(modal(A));
    await openReject();
    fireEvent.change(notesBox(), { target: { value: 'secret about one' } });
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await openReject();
    expect(notesBox().value).toBe('');
  });

  it('switching to another candidate with the dialog open shows an empty, closed dialog', async () => {
    const { rerender } = renderWithToast(modal(A));
    await openReject();
    fireEvent.change(notesBox(), { target: { value: 'secret about one' } });
    rerender(modal(B));
    await waitFor(() => expect(screen.queryByPlaceholderText('Add any internal decision notes...')).toBeNull());
    await openReject();
    expect(notesBox().value).toBe('');
  });

  it('closing the panel and opening another candidate starts clean', async () => {
    const { rerender } = renderWithToast(modal(A));
    await openReject();
    fireEvent.change(notesBox(), { target: { value: 'secret about one' } });
    rerender(modal(A, false));
    rerender(modal(B, true));
    await openReject();
    expect(notesBox().value).toBe('');
  });
});
