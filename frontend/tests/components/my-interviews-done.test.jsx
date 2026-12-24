import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MyInterviewsView } from '../../src/modules/recruitment/MyInterviewsView';

const row = (status, extra = {}) => ({ name: `I-${status}`, applicant_id: 'A1', applicant_name: `Cand ${status}`, status, scheduled_on: '2026-12-29', from_time: '09:00:00', ...extra });
const show = (list) => render(<MyInterviewsView interviews={list} onOpenFeedback={vi.fn()} onOpenCandidate={vi.fn()} />);

describe('My interviews: feedback state', () => {
  it.each(['Completed', 'Cleared', 'Rejected', 'Under Review'])('a %s interview shows a plain "Feedback submitted" note, not a button', (status) => {
    show([row(status)]);
    const note = screen.getByTestId('feedback-done');
    expect(note).toHaveTextContent('Feedback submitted');
    expect(note.tagName).toBe('SPAN');
    expect(screen.queryByRole('button', { name: /Submit Feedback/ })).toBeNull();
  });

  it('a pending interview still offers the Submit Feedback button and no done note', () => {
    show([row('Pending')]);
    expect(screen.getByRole('button', { name: /Submit Feedback/ })).toBeInTheDocument();
    expect(screen.queryByTestId('feedback-done')).toBeNull();
  });
});
