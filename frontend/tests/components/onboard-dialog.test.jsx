import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

const getOnboardingOptions = vi.fn();
vi.mock('../../src/api/recruitmentApi', () => ({
  recruitmentApi: { getOnboardingOptions: (...a) => getOnboardingOptions(...a) },
}));

import { OnboardDialog } from '../../src/modules/recruitment/OnboardDialog';

const OPTIONS = { department: 'Engineering - ST', leave_policies: ['LP-2026', 'LP-2025'], default_leave_policy: 'LP-2026', user_exists: false, email: 'c@x.com' };
const open = (props = {}) => {
  const onConfirm = props.onConfirm || vi.fn().mockResolvedValue(undefined);
  const utils = render(<OnboardDialog isOpen onClose={() => {}} applicantId="A1" candidateName="Cand One" onConfirm={onConfirm} {...props} />);
  return { onConfirm, ...utils };
};
const box = (name) => screen.getByRole('checkbox', { name: new RegExp(name) });

beforeEach(() => { getOnboardingOptions.mockReset().mockResolvedValue({ data: OPTIONS }); });

describe('OnboardDialog', () => {
  it('starts with every step ticked and shows what each will do', async () => {
    open();
    expect(await screen.findByText(/Uses the job opening's department: Engineering - ST/)).toBeInTheDocument();
    for (const n of ['Assign leaves', 'Create a user account', 'Assign the department']) expect(box(n)).toBeChecked();
    expect(screen.getByLabelText('Leave policy')).toHaveValue('LP-2026');
    expect(screen.getByText(/Creates a login for c@x.com/)).toBeInTheDocument();
  });

  it('confirms with all steps on and the default policy', async () => {
    const { onConfirm } = open();
    await screen.findByLabelText('Leave policy');
    fireEvent.click(screen.getByRole('button', { name: /Onboard employee/ }));
    await waitFor(() => expect(onConfirm).toHaveBeenCalledTimes(1));
    expect(onConfirm.mock.calls[0][0]).toEqual({ assign_leaves: true, create_user: true, assign_department: true, leave_policy: 'LP-2026' });
  });

  it('sends false for a step that was unticked, and no policy when leaves are off', async () => {
    const { onConfirm } = open();
    await screen.findByLabelText('Leave policy');
    fireEvent.click(box('Assign leaves'));
    fireEvent.click(box('Create a user account'));
    expect(screen.queryByLabelText('Leave policy')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Onboard employee/ }));
    await waitFor(() => expect(onConfirm).toHaveBeenCalled());
    expect(onConfirm.mock.calls[0][0]).toEqual({ assign_leaves: false, create_user: false, assign_department: true, leave_policy: undefined });
  });

  it('sends the policy HR picked', async () => {
    const { onConfirm } = open();
    fireEvent.change(await screen.findByLabelText('Leave policy'), { target: { value: 'LP-2025' } });
    fireEvent.click(screen.getByRole('button', { name: /Onboard employee/ }));
    await waitFor(() => expect(onConfirm).toHaveBeenCalled());
    expect(onConfirm.mock.calls[0][0].leave_policy).toBe('LP-2025');
  });

  it('says so when there is no leave policy or no department, and when the user already exists', async () => {
    getOnboardingOptions.mockResolvedValue({ data: { department: null, leave_policies: [], default_leave_policy: null, user_exists: true, email: 'c@x.com' } });
    open();
    expect(await screen.findByText(/No leave policy exists yet/)).toBeInTheDocument();
    expect(screen.getByText(/has no department, so none will be set/)).toBeInTheDocument();
    expect(screen.getByText(/already exists. It will be linked/)).toBeInTheDocument();
  });

  it('still lets HR continue when the details cannot be loaded', async () => {
    getOnboardingOptions.mockRejectedValue(new Error('boom'));
    const { onConfirm } = open();
    expect(await screen.findByText(/Could not load the details/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Onboard employee/ }));
    await waitFor(() => expect(onConfirm).toHaveBeenCalled());
    expect(onConfirm.mock.calls[0][0]).toMatchObject({ assign_leaves: true, create_user: true, assign_department: true });
  });

  it('a triple click sends one request', async () => {
    let release;
    const onConfirm = vi.fn(() => new Promise((r) => { release = r; }));
    open({ onConfirm });
    await screen.findByLabelText('Leave policy');
    const btn = screen.getByRole('button', { name: /Onboard employee/ });
    fireEvent.click(btn); fireEvent.click(btn); fireEvent.click(btn);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    release();
  });

  it('resets to all-ticked for the next candidate', async () => {
    const { rerender } = open();
    await screen.findByLabelText('Leave policy');
    fireEvent.click(box('Assign the department'));
    expect(box('Assign the department')).not.toBeChecked();
    rerender(<OnboardDialog isOpen onClose={() => {}} applicantId="A2" candidateName="Other" onConfirm={vi.fn()} />);
    await waitFor(() => expect(getOnboardingOptions).toHaveBeenCalledWith('A2', undefined));
    expect(box('Assign the department')).toBeChecked();
  });
});
