import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { ToastProvider } from '../../src/components/common/Toast';

const callApi = vi.fn();
vi.mock('../../src/api/client', async (orig) => ({ ...(await orig()), callApi: (...a) => callApi(...a) }));
vi.mock('../../src/api/recruitmentApi', () => ({
  recruitmentApi: {
    getApplicantNotes: vi.fn().mockResolvedValue({ data: [] }),
    getApplicantEmails: vi.fn().mockResolvedValue({ data: [] }),
    getApplicantInterviews: vi.fn().mockResolvedValue({ data: [] }),
    getRejectionEmailPreview: vi.fn().mockResolvedValue({ data: {} }),
  },
}));
vi.mock('../../src/components/EmployeeSelect', () => ({ default: () => null }));

import { ApplicantDetailModal } from '../../src/modules/recruitment/ApplicantDetailModal';

const benched = (extra = {}) => ({
  name: 'A1', applicant_name: 'Cand One', email_id: 'c@x.com', phone_number: '1', job_title: 'J1',
  resume_attachment: '/files/r.pdf', stage: 'Hold', status: 'Hold', pipeline_stage: 'bench', benched_from_stage: 'Interview Completed', ...extra,
});
const jobs = [
  { name: 'J1', job_title: 'Developer', status: 'Open' },
  { name: 'J2', job_title: 'Designer', status: 'Open' },
  { name: 'J3', job_title: 'Old Role', status: 'Closed' },
];
const setup = (applicant = benched()) => {
  const onDecision = vi.fn();
  render(<ToastProvider><ApplicantDetailModal isOpen onClose={() => {}} applicant={applicant} onDecision={onDecision} jobOpenings={jobs} /></ToastProvider>);
  return onDecision;
};
const openDialog = async () => { fireEvent.click(await screen.findByRole('button', { name: 'Reconsider' })); return screen.findByLabelText('Reconsider'); };

beforeEach(() => callApi.mockReset().mockResolvedValue({ data: [] }));

describe('reconsider a benched candidate', () => {
  it('the footer button says Reconsider and the dialog offers both choices', async () => {
    setup();
    const select = await openDialog();
    const options = within(select).getAllByRole('option').map((o) => o.textContent);
    expect(options[0]).toBe('Back to Interview Completed (where they were benched from)');
    expect(options[1]).toBe('For a new role (a copy starts in Applied)');
    expect(screen.queryByText('Reconsider for New Role')).toBeNull();
  });

  it('defaults to going back to the stage they were benched from', async () => {
    const onDecision = setup();
    await openDialog();
    fireEvent.click(screen.getByRole('button', { name: /Confirm Reconsider/ }));
    expect(onDecision).toHaveBeenCalledTimes(1);
    expect(onDecision.mock.calls[0][1]).toBe('Reconsider');
    expect(onDecision.mock.calls[0][5]).toBeUndefined();
  });

  it('older benched records without memory fall back to Shortlisted in the label', async () => {
    setup(benched({ benched_from_stage: undefined }));
    const select = await openDialog();
    expect(within(select).getAllByRole('option')[0].textContent).toContain('Back to Shortlisted');
  });

  it('new role needs a job opening, hides closed openings, then sends ReconsiderNew with it', async () => {
    const onDecision = setup();
    const select = await openDialog();
    fireEvent.change(select, { target: { value: 'new' } });
    const opening = await screen.findByLabelText(/Job opening for the new application/);
    expect(within(opening).queryByText('Old Role')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Confirm Reconsider/ }));
    expect(onDecision).not.toHaveBeenCalled();
    fireEvent.change(opening, { target: { value: 'J2' } });
    fireEvent.click(screen.getByRole('button', { name: /Confirm Reconsider/ }));
    await waitFor(() => expect(onDecision).toHaveBeenCalledTimes(1));
    const args = onDecision.mock.calls[0];
    expect([args[1], args[5]]).toEqual(['ReconsiderNew', 'J2']);
  });

  it('the choice resets for the next time the dialog opens', async () => {
    setup();
    let select = await openDialog();
    fireEvent.change(select, { target: { value: 'new' } });
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    select = await openDialog();
    expect(select.value).toBe('same');
  });
});
