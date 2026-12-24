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
vi.mock('../../src/api/client', async (orig) => ({ ...(await orig()), callApi: vi.fn().mockResolvedValue({ data: [] }), uploadFile: (...a) => uploadFile(...a) }));
vi.mock('../../src/components/EmployeeSelect', () => ({ default: () => null }));
vi.mock('../../src/components/common/ConfirmDialog', () => ({ confirmAction: vi.fn().mockResolvedValue(true) }));

import { ApplicantDetailModal } from '../../src/modules/recruitment/ApplicantDetailModal';

const base = { name: 'A1', applicant_name: 'Cand One', email_id: 'c@x.com', phone_number: '1', job_title: 'J', stage: 'Accepted', status: 'Accepted' };
const open = (extra = {}, props = {}) => render(<ToastProvider><ApplicantDetailModal isOpen onClose={props.onClose || (() => {})} onRefresh={props.onRefresh} applicant={{ ...base, ...extra }} /></ToastProvider>);

beforeEach(() => { Object.values(api).forEach((f) => f.mockClear()); uploadFile.mockReset().mockResolvedValue({ file_url: '/private/files/signed.pdf' }); });

describe('Offer Accepted stage in the profile', () => {
  it('offers Onboard only at the Offer Accepted stage', async () => {
    open({ pipeline_stage: 'offer_accepted' });
    expect(await screen.findByRole('button', { name: 'Onboard as Employee' })).toBeInTheDocument();
    expect(screen.queryByText('Send Offer Letter')).toBeNull();
    expect(screen.queryByText(/Onboarding opens once/)).toBeNull();
  });

  it.each(['selected', 'offer_sent', 'interview_completed'])('hides Onboard at %s', async (stage) => {
    open({ pipeline_stage: stage });
    await screen.findByText('Reject');
    expect(screen.queryByRole('button', { name: 'Onboard as Employee' })).toBeNull();
    expect(screen.queryByText(/Onboarding opens once/)).toBeNull();
  });

  it.each(['Draft', 'Rejected', 'Accepted'])('no Mark Offer Accepted for a %s offer', async (status) => {
    open({ pipeline_stage: 'selected', offer: { name: 'OFF-1', status } });
    await screen.findByText('Reject');
    expect(screen.queryByRole('button', { name: 'Mark Offer Accepted' })).toBeNull();
  });

  it('a sent offer that HR tracks as Ready to Send can still be accepted', async () => {
    open({ pipeline_stage: 'selected', offer: { name: 'OFF-1', status: 'Ready to Send' } });
    expect(await screen.findByRole('button', { name: 'Mark Offer Accepted' })).toBeInTheDocument();
  });

  it('offers Mark Offer Accepted while the offer awaits an answer, and not otherwise', async () => {
    const { unmount } = open({ pipeline_stage: 'offer_sent', offer: { name: 'OFF-1', status: 'Awaiting Response' } });
    expect(await screen.findByRole('button', { name: 'Mark Offer Accepted' })).toBeInTheDocument();
    unmount();
    const second = open({ pipeline_stage: 'selected' });
    await screen.findByText('Reject');
    expect(screen.queryByRole('button', { name: 'Mark Offer Accepted' })).toBeNull();
    second.unmount();
    open({ pipeline_stage: 'offer_accepted', offer: { name: 'OFF-1', status: 'Accepted' } });
    await screen.findByRole('button', { name: 'Onboard as Employee' });
    expect(screen.queryByRole('button', { name: 'Mark Offer Accepted' })).toBeNull();
  });

  const dialogFile = () => { const d = screen.getAllByRole('dialog'); return d[d.length - 1].querySelector('input[type=file]'); };
  const offerSent = { pipeline_stage: 'offer_sent', offer: { name: 'OFF-1', status: 'Awaiting Response' } };
  const openAccept = async () => { fireEvent.click(await screen.findByRole('button', { name: 'Mark Offer Accepted' })); return screen.findByText('Mark offer as accepted'); };

  it('Mark Offer Accepted opens a dialog with an optional contract upload; confirming without a file just accepts', async () => {
    const onRefresh = vi.fn();
    open(offerSent, { onRefresh });
    await openAccept();
    expect(screen.getByText('Optional')).toBeInTheDocument();
    expect(api.acceptOffer).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Mark accepted' }));
    await waitFor(() => expect(api.acceptOffer).toHaveBeenCalledWith('OFF-1', undefined));
    expect(uploadFile).not.toHaveBeenCalled();
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
  });

  it('with a contract chosen it uploads privately first, then accepts with that file in one call', async () => {
    open(offerSent);
    await openAccept();
    const input = dialogFile();
    fireEvent.change(input, { target: { files: [new File(['x'], 'signed.pdf', { type: 'application/pdf' })] } });
    expect(await screen.findByTestId('accept-file-name')).toHaveTextContent('signed.pdf');
    fireEvent.click(screen.getByRole('button', { name: 'Mark accepted and save contract' }));
    await waitFor(() => expect(api.acceptOffer).toHaveBeenCalledWith('OFF-1', '/private/files/signed.pdf'));
    expect(uploadFile.mock.calls[0][1]).toMatchObject({ isPrivate: true, doctype: 'Job Applicant', docname: 'A1' });
  });

  it('refuses a wrong type or an oversized file in the dialog and keeps Mark accepted working without it', async () => {
    open(offerSent);
    await openAccept();
    const input = dialogFile();
    fireEvent.change(input, { target: { files: [new File(['x'], 'run.exe')] } });
    expect(await screen.findByRole('alert')).toHaveTextContent(/PDF, Word document or image/);
    const big = new File(['x'], 'big.pdf'); Object.defineProperty(big, 'size', { value: 11 * 1024 * 1024 });
    fireEvent.change(input, { target: { files: [big] } });
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/10MB/));
    expect(screen.queryByTestId('accept-file-name')).toBeNull();
    expect(screen.getByRole('button', { name: 'Mark accepted' })).toBeEnabled();
  });

  it('a triple click sends one request', async () => {
    let release;
    api.acceptOffer.mockImplementationOnce(() => new Promise((r) => { release = () => r({ message: 'ok' }); }));
    open(offerSent);
    await openAccept();
    const btn = screen.getByRole('button', { name: 'Mark accepted' });
    fireEvent.click(btn); fireEvent.click(btn); fireEvent.click(btn);
    expect(api.acceptOffer).toHaveBeenCalledTimes(1);
    release();
  });

  it('a server error stays in the dialog, nothing refreshes, and it can be retried', async () => {
    api.acceptOffer.mockRejectedValueOnce(new Error('That file belongs to another record.'));
    const onRefresh = vi.fn();
    open(offerSent, { onRefresh });
    await openAccept();
    fireEvent.click(screen.getByRole('button', { name: 'Mark accepted' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/belongs to another record/);
    expect(onRefresh).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Mark accepted' }));
    await waitFor(() => expect(api.acceptOffer).toHaveBeenCalledTimes(2));
  });

  it('an upload failure stops before the offer is changed', async () => {
    uploadFile.mockRejectedValueOnce(new Error('Upload failed'));
    open(offerSent);
    await openAccept();
    fireEvent.change(dialogFile(), { target: { files: [new File(['x'], 'signed.pdf')] } });
    fireEvent.click(await screen.findByRole('button', { name: 'Mark accepted and save contract' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Upload failed');
    expect(api.acceptOffer).not.toHaveBeenCalled();
  });

  it('cancel closes it, and reopening starts clean', async () => {
    open(offerSent);
    await openAccept();
    fireEvent.change(dialogFile(), { target: { files: [new File(['x'], 'signed.pdf')] } });
    await screen.findByTestId('accept-file-name');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByText('Mark offer as accepted')).toBeNull());
    await openAccept();
    expect(screen.queryByTestId('accept-file-name')).toBeNull();
    expect(api.acceptOffer).not.toHaveBeenCalled();
  });

  it('shows the pipeline step, and no Onboard button once hired', async () => {
    open({ pipeline_stage: 'hired', employee: 'EMP-1' });
    expect(await screen.findByText(/Onboarded as EMP-1/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Onboard as Employee' })).toBeNull();
  });

  it('Onboard opens the options dialog; confirming calls the API with the choices and closes the profile', async () => {
    const onClose = vi.fn(); const onRefresh = vi.fn();
    open({ pipeline_stage: 'offer_accepted' }, { onClose, onRefresh });
    fireEvent.click(await screen.findByRole('button', { name: 'Onboard as Employee' }));
    fireEvent.click(await screen.findByRole('checkbox', { name: /Create a user account/ }));
    fireEvent.click(screen.getByRole('button', { name: /^Onboard employee/ }));
    await waitFor(() => expect(api.onboardCandidate).toHaveBeenCalledTimes(1));
    expect(api.onboardCandidate).toHaveBeenCalledWith('A1', { assign_leaves: true, create_user: false, assign_department: true, leave_policy: 'LP' });
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(onRefresh).toHaveBeenCalled();
  });

  it('a failed onboarding keeps the profile open', async () => {
    api.onboardCandidate.mockRejectedValueOnce(new Error('nope'));
    const onClose = vi.fn();
    open({ pipeline_stage: 'offer_accepted' }, { onClose });
    fireEvent.click(await screen.findByRole('button', { name: 'Onboard as Employee' }));
    fireEvent.click(await screen.findByRole('button', { name: /^Onboard employee/ }));
    await waitFor(() => expect(api.onboardCandidate).toHaveBeenCalled());
    await screen.findByText('nope');
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe('Signed contract', () => {
  it('is only there at Offer Accepted and Hired', async () => {
    const { unmount } = open({ pipeline_stage: 'selected' });
    await screen.findByText('Resume / CV Document');
    expect(screen.queryByTestId('signed-contract')).toBeNull();
    unmount();
    open({ pipeline_stage: 'offer_accepted' });
    expect(await screen.findByTestId('signed-contract')).toBeInTheDocument();
    expect(screen.getByText('Optional')).toBeInTheDocument();
  });

  it('uploads privately and attaches the file', async () => {
    open({ pipeline_stage: 'offer_accepted' });
    const input = (await screen.findByTestId('signed-contract')).querySelector('input[type=file]');
    const file = new File(['x'], 'signed.pdf', { type: 'application/pdf' });
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() => expect(api.attachSignedContract).toHaveBeenCalledWith('A1', '/private/files/signed.pdf'));
    expect(uploadFile.mock.calls[0][1]).toMatchObject({ isPrivate: true, doctype: 'Job Applicant', docname: 'A1' });
  });

  it('rejects a wrong type or a huge file without uploading', async () => {
    open({ pipeline_stage: 'offer_accepted' });
    const input = (await screen.findByTestId('signed-contract')).querySelector('input[type=file]');
    fireEvent.change(input, { target: { files: [new File(['x'], 'run.exe')] } });
    expect(await screen.findByRole('alert')).toHaveTextContent(/PDF, Word document or image/);
    const big = new File(['x'], 'big.pdf'); Object.defineProperty(big, 'size', { value: 11 * 1024 * 1024 });
    fireEvent.change(input, { target: { files: [big] } });
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/10MB/));
    expect(uploadFile).not.toHaveBeenCalled();
  });

  it('shows the file with Replace and Remove, and removing calls the API', async () => {
    open({ pipeline_stage: 'offer_accepted', signed_contract: '/private/files/signed%20contract.pdf' });
    const card = await screen.findByTestId('signed-contract');
    expect(card).toHaveTextContent('signed contract.pdf');
    expect(card.querySelector('a')).toHaveAttribute('href', '/private/files/signed%20contract.pdf');
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(api.removeSignedContract).toHaveBeenCalledWith('A1'));
  });

  it('shows an upload error from the server', async () => {
    api.attachSignedContract.mockRejectedValueOnce(new Error('That file belongs to another record.'));
    open({ pipeline_stage: 'offer_accepted' });
    const input = (await screen.findByTestId('signed-contract')).querySelector('input[type=file]');
    fireEvent.change(input, { target: { files: [new File(['x'], 'a.pdf')] } });
    expect(await screen.findByText(/belongs to another record/)).toBeInTheDocument();
  });
});
