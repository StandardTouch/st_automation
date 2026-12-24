import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { KanbanBoard } from '../../src/modules/recruitment/KanbanBoard';

const card = (pipeline_stage, offer) => ({ name: 'A1', applicant_name: 'Cand', pipeline_stage, pipeline_badges: [], offer });
const show = (applicant) => render(<KanbanBoard pipelineData={{ board: { [applicant.pipeline_stage]: [applicant] }, counts: { [applicant.pipeline_stage]: 1 } }} onOpenApplicant={vi.fn()} onRefresh={vi.fn()} jobOpenings={[]} />);

describe('Kanban offer line', () => {
  it('a queued offer in Offer Sent does not say "not yet sent" next to "Awaiting response"', () => {
    show(card('offer_sent', { name: 'OFF-1', status: 'Awaiting Response' }));
    expect(screen.getByText(/email is queued, not delivered yet/)).toBeInTheDocument();
    expect(screen.queryByText(/not yet sent/)).toBeNull();
  });
  it('a selected candidate with an unsent offer still says not yet sent', () => {
    show(card('selected', { name: 'OFF-1', status: 'Draft' }));
    expect(screen.getByText(/OFF-1: not yet sent/)).toBeInTheDocument();
  });
  it('shows who the offer went to when known', () => {
    show(card('offer_sent', { name: 'OFF-1', status: 'Awaiting Response', sent_to: 'c@x.com' }));
    expect(screen.getByText('c@x.com')).toBeInTheDocument();
  });
  it('an accepted offer says accepted', () => {
    show(card('offer_accepted', { name: 'OFF-1', status: 'Accepted' }));
    expect(screen.getByText(/OFF-1: accepted/)).toBeInTheDocument();
  });
});
