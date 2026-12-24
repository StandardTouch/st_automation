import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, act } from '@testing-library/react';
import { ToastProvider } from '../../src/components/common/Toast';

const callApi = vi.fn();
vi.mock('../../src/api/client', async (orig) => ({ ...(await orig()), callApi: (...a) => callApi(...a) }));
const getApplicantNotes = vi.fn();
vi.mock('../../src/api/recruitmentApi', () => ({
  recruitmentApi: {
    getApplicantNotes: (...a) => getApplicantNotes(...a),
    getApplicantEmails: vi.fn().mockResolvedValue({ data: [] }),
    getApplicantInterviews: vi.fn().mockResolvedValue({ data: [] }),
    getRejectionEmailPreview: vi.fn().mockResolvedValue({ data: {} }),
  },
}));
vi.mock('../../src/components/EmployeeSelect', () => ({ default: () => null }));

import { ApplicantDetailModal } from '../../src/modules/recruitment/ApplicantDetailModal';

const mk = (name, extra = {}) => ({
  name, applicant_name: name, email_id: `${name}@x.com`, phone_number: '1', job_title: 'J',
  resume_attachment: '/files/r.pdf', stage: 'Open', status: 'Open', pipeline_stage: 'applied', ...extra,
});
const modal = (a) => <ToastProvider><ApplicantDetailModal isOpen onClose={() => {}} applicant={a} onDecision={vi.fn()} /></ToastProvider>;
const entry = (note) => ({ stage: 'Rejected', label: 'Rejected', note, by: 'HR', at: '2026-12-20 10:00:00' });

beforeEach(() => { callApi.mockReset().mockResolvedValue({ data: [] }); getApplicantNotes.mockReset(); });

describe('stage notes loading', () => {
  it('a slow answer for the previous candidate never shows on the current one', async () => {
    let resolveA;
    getApplicantNotes.mockImplementation((id) => (id === 'A' ? new Promise((r) => { resolveA = r; }) : Promise.resolve({ data: [entry('note for B')] })));
    const { rerender } = render(modal(mk('A')));
    rerender(modal(mk('B')));
    await screen.findByText('note for B');
    await act(async () => { resolveA({ data: [entry('note for A')] }); });
    expect(screen.queryByText('note for A')).toBeNull();
    expect(screen.getByText('note for B')).toBeInTheDocument();
  });

  it('a failing notes request does not break the panel', async () => {
    getApplicantNotes.mockRejectedValue(new Error('boom'));
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
    render(modal(mk('A')));
    await waitFor(() => expect(getApplicantNotes).toHaveBeenCalled());
    expect(screen.getByText('A')).toBeInTheDocument();
    expect(screen.queryByTestId('notes-timeline')).toBeNull();
    spy.mockRestore();
  });

  it('interviewers (read-only) never request notes', async () => {
    render(modal(mk('A', { read_only: true })));
    await new Promise((r) => setTimeout(r, 50));
    expect(getApplicantNotes).not.toHaveBeenCalled();
  });

  it('reloads notes when the candidate stage changes', async () => {
    getApplicantNotes.mockResolvedValue({ data: [] });
    const { rerender } = render(modal(mk('A')));
    await waitFor(() => expect(getApplicantNotes).toHaveBeenCalledTimes(1));
    rerender(modal(mk('A', { stage: 'Rejected' })));
    await waitFor(() => expect(getApplicantNotes).toHaveBeenCalledTimes(2));
  });
});

describe('rejection reason is not shown twice', () => {
  const rejected = mk('R', { stage: 'Rejected', status: 'Rejected', rejection_reason: 'too junior' });
  it('shows the fallback block when the notes card has no rejection entry', async () => {
    getApplicantNotes.mockResolvedValue({ data: [] });
    render(modal(rejected));
    await waitFor(() => expect(getApplicantNotes).toHaveBeenCalled());
    expect(screen.getByText('Reason for rejection')).toBeInTheDocument();
  });
  it('hides it once the notes card carries the rejection', async () => {
    getApplicantNotes.mockResolvedValue({ data: [entry('too junior')] });
    render(modal(rejected));
    await screen.findByText('too junior');
    expect(screen.queryByText('Reason for rejection')).toBeNull();
  });
});
