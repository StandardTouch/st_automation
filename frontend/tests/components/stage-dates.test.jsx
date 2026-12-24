import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { ToastProvider } from '../../src/components/common/Toast';

const api = {
  getApplicantNotes: vi.fn().mockResolvedValue({ data: [] }),
  getApplicantEmails: vi.fn().mockResolvedValue({ data: [] }),
  getApplicantInterviews: vi.fn().mockResolvedValue({ data: [] }),
  getOnboardingOptions: vi.fn().mockResolvedValue({ data: { department: 'Eng', leave_policies: ['LP'], default_leave_policy: 'LP', email: 'c@x.com' } }),
  onboardCandidate: vi.fn().mockResolvedValue({ message: 'Onboarded', data: { warnings: [] } }),
  attachSignedContract: vi.fn().mockResolvedValue({ message: 'Signed contract saved.' }),
  acceptOffer: vi.fn().mockResolvedValue({ message: 'Offer marked as accepted.' }),
  removeSignedContract: vi.fn().mockResolvedValue({ message: 'Signed contract removed.' }),
};
vi.mock('../../src/api/recruitmentApi', () => ({ recruitmentApi: new Proxy({}, { get: (_, k) => (...a) => api[k](...a) }) }));
const uploadFile = vi.fn();
const callApi = vi.fn();
vi.mock('../../src/api/client', async (orig) => ({ ...(await orig()), callApi: (...a) => callApi(...a), uploadFile: (...a) => uploadFile(...a) }));
vi.mock('../../src/components/EmployeeSelect', () => ({ default: () => null }));
vi.mock('../../src/components/common/ConfirmDialog', () => ({ confirmAction: vi.fn().mockResolvedValue(true) }));

import { ApplicantDetailModal, shortStageDate } from '../../src/modules/recruitment/ApplicantDetailModal';

const base = { name: 'A1', applicant_name: 'Cand One', email_id: 'c@x.com', phone_number: '1', job_title: 'J', stage: 'Accepted', status: 'Accepted' };
const open = (extra = {}, props = {}) => render(<ToastProvider><ApplicantDetailModal isOpen onClose={props.onClose || (() => {})} onRefresh={props.onRefresh} applicant={{ ...base, ...extra }} /></ToastProvider>);

beforeEach(() => { callApi.mockReset().mockResolvedValue({ data: [] }); Object.values(api).forEach((f) => f.mockClear()); uploadFile.mockReset().mockResolvedValue({ file_url: '/private/files/signed.pdf' }); });

const thisYear = new Date().getFullYear();
const D = (m, d, h = 10) => `${thisYear}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')} ${String(h).padStart(2, '0')}:05:09.123456`;

describe('shortStageDate', () => {
  it('formats a server time as day and month', () => expect(shortStageDate(D(12, 24))).toBe('24 Dec'));
  it('adds the year when it is not this year', () => expect(shortStageDate('2020-03-05 10:00:00.000001')).toBe('5 Mar 2020'));
  it.each([undefined, null, '', 'not a date'])('gives nothing for %s', (v) => expect(shortStageDate(v)).toBe(''));
});

describe('Pipeline progress dates', () => {
  it('shows the date under every reached step, and none under steps not reached yet', async () => {
    open({ pipeline_stage: 'selected', stage_dates: { applied: D(12, 1), shortlisted: D(12, 2), interview_scheduled: D(12, 5), interview_completed: D(12, 9), selected: D(12, 10), offer_sent: D(12, 20) } });
    expect(await screen.findByTestId('step-date-applied')).toHaveTextContent('1 Dec');
    expect(screen.getByTestId('step-date-shortlisted')).toHaveTextContent('2 Dec');
    expect(screen.getByTestId('step-date-selected')).toHaveTextContent('10 Dec');
    expect(screen.queryByTestId('step-date-offer_sent')).toBeNull();
  });

  it('a step with no record shows no date instead of a guess', async () => {
    open({ pipeline_stage: 'selected', stage_dates: { applied: D(12, 1), selected: D(12, 10) } });
    await screen.findByTestId('step-date-applied');
    expect(screen.queryByTestId('step-date-shortlisted')).toBeNull();
    expect(screen.queryByTestId('step-date-interview_scheduled')).toBeNull();
  });

  it('works with no dates at all (older server or no records)', async () => {
    open({ pipeline_stage: 'selected' });
    await screen.findByText('Pipeline Progress');
    expect(document.querySelector('[data-testid^="step-date-"]')).toBeNull();
  });

  it('shows no dates for archived candidates', async () => {
    open({ pipeline_stage: 'rejected', stage_dates: { applied: D(12, 1) } });
    await screen.findByText('Pipeline Progress');
    expect(document.querySelector('[data-testid^="step-date-"]')).toBeNull();
  });

  it('hired shows the hire date on the last step', async () => {
    open({ pipeline_stage: 'hired', employee: 'EMP-1', stage_dates: { applied: D(12, 1), hired: D(12, 24) } });
    expect(await screen.findByTestId('step-date-hired')).toHaveTextContent('24 Dec');
  });
});

describe('Pipeline progress dates loaded by the profile', () => {
  it('fetches the dates when the card does not carry them', async () => {
    callApi.mockImplementation(async (m) => (/get_applicant_details/.test(m) ? { data: { stage_dates: { applied: D(12, 1), selected: D(12, 10) } } } : { data: [] }));
    open({ pipeline_stage: 'selected' });
    expect(await screen.findByTestId('step-date-selected')).toHaveTextContent('10 Dec');
    expect(callApi.mock.calls.some((c) => /get_applicant_details/.test(c[0]) && c[1].applicant_id === 'A1')).toBe(true);
  });

  it('does not fetch when the dates are already there, nor for a read-only interviewer', async () => {
    open({ pipeline_stage: 'selected', stage_dates: { applied: D(12, 1) } });
    await screen.findByTestId('step-date-applied');
    expect(callApi.mock.calls.filter((c) => /get_applicant_details/.test(c[0]))).toHaveLength(0);
  });

  it('a read-only interviewer view fetches nothing and shows no progress bar', async () => {
    open({ read_only: true, pipeline_stage: undefined });
    await screen.findByText('Cand One');
    expect(callApi.mock.calls.filter((c) => /get_applicant_details/.test(c[0]))).toHaveLength(0);
    expect(screen.queryByText('Pipeline Progress')).toBeNull();
  });

  it('a failed fetch leaves the bar without dates and does not break the profile', async () => {
    callApi.mockImplementation(async (m) => { if (/get_applicant_details/.test(m)) throw new Error('boom'); return { data: [] }; });
    open({ pipeline_stage: 'selected' });
    await screen.findByText('Pipeline Progress');
    expect(document.querySelector('[data-testid^="step-date-"]')).toBeNull();
  });
});

describe('Signed contract hint', () => {
  it('does not talk about onboarding once the candidate is hired', async () => {
    open({ pipeline_stage: 'hired', employee: 'EMP-1' });
    await screen.findByTestId('signed-contract');
    expect(screen.queryByText(/onboard the employee without it/)).toBeNull();
  });
  it('still says it before onboarding', async () => {
    open({ pipeline_stage: 'offer_accepted' });
    expect(await screen.findByText(/You can onboard the employee without it/)).toBeInTheDocument();
  });
});
