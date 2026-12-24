import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent, waitFor, act, within } from '@testing-library/react';
import { renderWithToast } from './helpers.jsx';
import { ToastProvider } from '../../src/components/common/Toast';

const callApi = vi.fn();
vi.mock('../../src/api/client', async (orig) => ({ ...(await orig()), callApi: (...a) => callApi(...a) }));
vi.mock('../../src/api/recruitmentApi', () => ({
  recruitmentApi: {
    getApplicantNotes: vi.fn().mockResolvedValue({ data: [] }),
    getApplicantEmails: vi.fn().mockResolvedValue({ data: [
      { name: 'E1', subject: 'Offer of Employment', recipients: 'c@x.com', creation: '2026-12-20 10:00:00', delivery_status: 'Sent',
        content: '<p>Hello body</p>', attachments: ['offer.pdf'] },
    ] }),
    getApplicantInterviews: vi.fn().mockResolvedValue({ data: [] }),
    getRejectionEmailPreview: vi.fn().mockResolvedValue({ data: {} }),
  },
}));
vi.mock('../../src/components/EmployeeSelect', () => ({ default: () => null }));

import { ApplicantDetailModal } from '../../src/modules/recruitment/ApplicantDetailModal';

const staff = {
  name: 'A1', applicant_name: 'Cand One', email_id: 'c@x.com', phone_number: '1', job_title: 'J',
  resume_attachment: '/files/my-resume.pdf', stage: 'Accepted', status: 'Accepted', pipeline_stage: 'selected',
};
const modal = (applicant) => <ApplicantDetailModal isOpen onClose={() => {}} applicant={applicant} />;

beforeEach(() => { callApi.mockReset().mockResolvedValue({ data: [] }); });

describe('applicant modal hooks', () => {
  it('does not crash when the applicant arrives after first render (hook order)', () => {
    const { rerender } = renderWithToast(modal(null));
    expect(() => rerender(<ToastProvider>{modal(staff)}</ToastProvider>)).not.toThrow();
  });
});

describe('email history preview', () => {
  it('renders the body in a script-less sandboxed iframe and lists attachments', async () => {
    renderWithToast(modal(staff));
    fireEvent.click(await screen.findByText('Preview Email'));
    const frame = await screen.findByTitle(/Email: Offer of Employment/);
    expect(frame.getAttribute('sandbox')).toBe('');
    expect(frame.getAttribute('srcdoc')).toContain('Hello body');
    expect(screen.getByText(/Attachments: offer.pdf/)).toBeInTheDocument();
  });
});

describe('offer letter dialog', () => {
  const dialogOf = () => screen.getByText('Offer Letter Attachment *').parentElement;
  const openDialog = async () => {
    fireEvent.click((await screen.findAllByText('Send Offer Letter'))[0]);
    await screen.findByText('Offer Letter Attachment *');
  };

  it('never pre-selects the resume; asks for an upload when no offer letter is on file', async () => {
    callApi.mockResolvedValue({ data: { offer_letter_file: null } });
    renderWithToast(modal(staff));
    await openDialog();
    await screen.findByText(/No offer letter on file yet/);
    expect(within(dialogOf()).queryByText(/my-resume\.pdf/)).toBeNull();
    const sends = screen.getAllByText('Send Offer Letter');
    expect(sends[sends.length - 1].closest('button').disabled).toBe(true);
  });

  it('pre-selects the offer letter already on file', async () => {
    callApi.mockResolvedValue({ data: { offer_letter_file: { file_url: '/private/files/o.pdf', file_name: 'o.pdf' } } });
    renderWithToast(modal(staff));
    await openDialog();
    await screen.findByText('o.pdf');
    expect(within(dialogOf()).queryByText(/my-resume\.pdf/)).toBeNull();
    const sends = screen.getAllByText('Send Offer Letter');
    await waitFor(() => expect(sends[sends.length - 1].closest('button').disabled).toBe(false));
  });

  it('a fast double click sends the offer once', async () => {
    callApi.mockImplementation((fn = '') => {
      if (fn.endsWith('get_applicant_details')) return Promise.resolve({ data: { offer_letter_file: { file_url: '/private/files/o.pdf', file_name: 'o.pdf' } } });
      if (fn.endsWith('send_offer_letter')) return new Promise((r) => setTimeout(() => r({ message: 'sent' }), 50));
      return Promise.resolve({ data: [] });
    });
    renderWithToast(modal(staff));
    await openDialog();
    await screen.findByText('o.pdf');
    const sends = screen.getAllByText('Send Offer Letter');
    const btn = sends[sends.length - 1].closest('button');
    await waitFor(() => expect(btn.disabled).toBe(false));
    await act(async () => { fireEvent.click(btn); fireEvent.click(btn); fireEvent.click(btn); });
    await waitFor(() => expect(callApi.mock.calls.filter((c) => (c[0] || '').endsWith('send_offer_letter')).length).toBe(1));
  });
});
