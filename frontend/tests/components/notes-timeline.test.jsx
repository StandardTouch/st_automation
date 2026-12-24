import React from 'react';
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { NotesTimeline, groupNotesByStage } from '../../src/modules/recruitment/NotesTimeline';

const e = (stage, label, note, by = 'HR One') => ({ stage, label, note, by, at: '2026-12-20 10:00:00' });

describe('NotesTimeline', () => {
  it('renders nothing without entries', () => {
    const { container } = render(<NotesTimeline entries={[]} />);
    expect(container.firstChild).toBeNull();
  });

  it('groups by stage in first-seen order and keeps entry order', () => {
    const g = groupNotesByStage([e('Shortlisted', 'Shortlisted', 'a'), e('Talent Pool / Bench', 'Moved', 'b'), e('Shortlisted', 'Shortlisted', 'c')]);
    expect(g.map((x) => x.stage)).toEqual(['Shortlisted', 'Talent Pool / Bench']);
    expect(g[0].items.map((x) => x.note)).toEqual(['a', 'c']);
  });

  it('shows who wrote it, the note, and a placeholder when the note is empty; html stays text', () => {
    render(<NotesTimeline entries={[e('Rejected', 'Rejected', 'Salary <b>too</b> high'), e('Selected', 'Selected', '')]} />);
    expect(screen.getByText('Rejected by HR One')).toBeInTheDocument();
    expect(screen.getByText('Salary <b>too</b> high')).toBeInTheDocument();
    expect(screen.getByText('No note added.')).toBeInTheDocument();
  });
});
