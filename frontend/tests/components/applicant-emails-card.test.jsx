import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { ToastProvider } from '../../src/components/common/Toast';

const getApplicantEmails = vi.fn();
// A plain rejection, not a vi.fn result: vitest reports rejected promises it records as unhandled.
let failNext = false;
vi.mock('../../src/api/recruitmentApi', () => ({
  recruitmentApi: {
    getApplicantNotes: vi.fn().mockResolvedValue({ data: [] }),
    getApplicantEmails: (...a) => { if (failNext) { getApplicantEmails(...a); return Promise.reject(new Error('boom')); } return getApplicantEmails(...a); },
    getApplicantInterviews: vi.fn().mockResolvedValue({ data: [] }),
  },
}));
vi.mock('../../src/api/client', async (orig) => ({ ...(await orig()), callApi: vi.fn().mockResolvedValue({ data: [] }) }));

import { ApplicantDetailModal } from '../../src/modules/recruitment/ApplicantDetailModal';

const app = (name) => ({ name, applicant_name: `Cand ${name}`, email_id: `${name}@x.com`, phone_number: '1', job_title: 'J', stage: 'Replied', status: 'Replied', pipeline_stage: 'shortlisted' });
const modal = (a) => <ToastProvider><ApplicantDetailModal isOpen onClose={() => {}} applicant={a} /></ToastProvider>;
const TITLE = 'Emails Sent & Communications';
const email = { name: 'E1', subject: 'Interview invite', recipients: 'a@x.com', creation: '2026-12-01 10:00:00', content: '<p>hi</p>', attachments: [] };

beforeEach(() => { getApplicantEmails.mockReset(); failNext = false; });

describe('Emails Sent & Communications card', () => {
  it('is hidden when no emails exist, with no empty placeholder', async () => {
    getApplicantEmails.mockResolvedValue({ data: [] });
    render(modal(app('A')));
    await waitFor(() => expect(getApplicantEmails).toHaveBeenCalled());
    expect(screen.queryByText(TITLE)).toBeNull();
    expect(screen.queryByText(/No emails sent yet/)).toBeNull();
  });

  it('appears with count, and Refresh, when emails exist', async () => {
    getApplicantEmails.mockResolvedValue({ data: [email] });
    render(modal(app('A')));
    expect(await screen.findByText(TITLE)).toBeInTheDocument();
    expect(screen.getByText('Interview invite')).toBeInTheDocument();
    expect(screen.getAllByText('1').length).toBeGreaterThan(0);
    expect(screen.getByTitle('Refresh emails')).toBeInTheDocument();
  });

  it('stays hidden if loading emails fails', async () => {
    failNext = true;
    render(modal(app('A')));
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByText(TITLE)).toBeNull();
  });

  it('hides again when switching to a candidate without emails, and does not keep the old list', async () => {
    getApplicantEmails.mockImplementation((id) => Promise.resolve({ data: id === 'A' ? [email] : [] }));
    const { rerender } = render(modal(app('A')));
    expect(await screen.findByText(TITLE)).toBeInTheDocument();
    rerender(modal(app('B')));
    await waitFor(() => expect(screen.queryByText(TITLE)).toBeNull());
    expect(screen.queryByText('Interview invite')).toBeNull();
  });

  it('a slow response for the previous candidate does not show their emails on the new one', async () => {
    let release;
    getApplicantEmails.mockImplementation((id) => id === 'A'
      ? new Promise((r) => { release = () => r({ data: [email] }); })
      : Promise.resolve({ data: [] }));
    const { rerender } = render(modal(app('A')));
    await waitFor(() => expect(getApplicantEmails).toHaveBeenCalledWith('A'));
    rerender(modal(app('B')));
    await waitFor(() => expect(getApplicantEmails).toHaveBeenCalledWith('B'));
    release();
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByText(TITLE)).toBeNull();
  });
});
