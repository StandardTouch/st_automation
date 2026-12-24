import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent, waitFor, act } from '@testing-library/react';
import { renderWithToast } from './helpers.jsx';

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

const applicant = {
  name: 'A1', applicant_name: 'Cand One', email_id: 'c@x.com', phone_number: '1', job_title: 'J',
  resume_attachment: '/files/r.pdf', stage: 'Open', status: 'Open', pipeline_stage: 'applied',
};

beforeEach(() => callApi.mockReset().mockResolvedValue({ data: [] }));

describe('decision dialog', () => {
  it('a fast double click on Confirm sends the decision once, and the next decision still works', async () => {
    const onDecision = vi.fn();
    renderWithToast(<ApplicantDetailModal isOpen onClose={() => {}} applicant={applicant} onDecision={onDecision} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Reject' }));
    const confirm = (await screen.findByText(/Confirm Reject/)).closest('button');
    await act(async () => { fireEvent.click(confirm); fireEvent.click(confirm); fireEvent.click(confirm); });
    expect(onDecision).toHaveBeenCalledTimes(1);
    // dialog reopened for another decision must work again
    fireEvent.click(await screen.findByRole('button', { name: 'Reject' }));
    const again = (await screen.findByText(/Confirm Reject/)).closest('button');
    await act(async () => { fireEvent.click(again); });
    await waitFor(() => expect(onDecision).toHaveBeenCalledTimes(2));
  });
});
