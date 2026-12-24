import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import { renderWithToast } from './helpers';

const acceptOffer = vi.fn();
const updateOfferStatus = vi.fn();
const uploadFile = vi.fn();
vi.mock('../../src/api/recruitmentApi', () => ({ recruitmentApi: { acceptOffer: (...a) => acceptOffer(...a) } }));
vi.mock('../../src/api/offerLetterApi', () => ({ offerLetterApi: { updateOfferStatus: (...a) => updateOfferStatus(...a), getResponsibilityPresets: vi.fn().mockResolvedValue({ data: [] }), getFormMetadata: vi.fn().mockResolvedValue({ data: {} }) } }));
vi.mock('../../src/api/client', async (orig) => ({ ...(await orig()), uploadFile: (...a) => uploadFile(...a) }));

import { OfferLettersView } from '../../src/modules/recruitment/OfferLettersView';
import { ConfirmHost } from '../../src/components/common/ConfirmDialog';

const OFFERS = [{ name: 'OFF-1', job_applicant: 'A1', applicant_name: 'Cand One', applicant_email: 'c@x.com', designation: 'Eng', status: 'Awaiting Response', offer_date: '2026-12-01' }];
const mount = (onRefresh = vi.fn()) => { renderWithToast(<><OfferLettersView isHR offers={OFFERS} onRefresh={onRefresh} /><ConfirmHost /></>); return onRefresh; };
const choose = (v) => fireEvent.change([...document.querySelectorAll('select')].find((s) => [...s.options].some((o) => o.value === 'Accepted')), { target: { value: v } });

beforeEach(() => {
  acceptOffer.mockReset().mockResolvedValue({ message: 'Offer marked as accepted.' });
  updateOfferStatus.mockReset().mockResolvedValue({ message: 'ok' });
  uploadFile.mockReset().mockResolvedValue({ file_url: '/private/files/s.pdf' });
});

describe('Offer Letters: accepting', () => {
  it('choosing Accepted opens the contract dialog instead of a plain confirm, and changes nothing yet', async () => {
    mount(); choose('Accepted');
    expect(await screen.findByText('Mark offer as accepted')).toBeInTheDocument();
    expect(screen.getByText('Optional')).toBeInTheDocument();
    expect(updateOfferStatus).not.toHaveBeenCalled();
    expect(acceptOffer).not.toHaveBeenCalled();
  });

  it('confirm without a file accepts via accept_offer, and refreshes', async () => {
    const onRefresh = mount(); choose('Accepted');
    fireEvent.click(await screen.findByRole('button', { name: 'Mark accepted' }));
    await waitFor(() => expect(acceptOffer).toHaveBeenCalledWith('OFF-1', undefined));
    expect(updateOfferStatus).not.toHaveBeenCalled();
    await waitFor(() => expect(onRefresh.mock.calls.length).toBeGreaterThan(1));
  });

  it('with a file it uploads to the candidate privately, then accepts with it', async () => {
    mount(); choose('Accepted');
    await screen.findByText('Mark offer as accepted');
    const dlg = screen.getAllByRole('dialog').pop();
    fireEvent.change(dlg.querySelector('input[type=file]'), { target: { files: [new File(['x'], 's.pdf')] } });
    fireEvent.click(await screen.findByRole('button', { name: 'Mark accepted and save contract' }));
    await waitFor(() => expect(acceptOffer).toHaveBeenCalledWith('OFF-1', '/private/files/s.pdf'));
    expect(uploadFile.mock.calls[0][1]).toMatchObject({ isPrivate: true, doctype: 'Job Applicant', docname: 'A1' });
  });

  it('Rejected keeps the plain confirm and the old status call', async () => {
    mount(); choose('Rejected');
    fireEvent.click(await screen.findByRole('button', { name: 'Mark rejected' }));
    await waitFor(() => expect(updateOfferStatus).toHaveBeenCalledWith('OFF-1', 'Rejected'));
    expect(acceptOffer).not.toHaveBeenCalled();
  });
});
