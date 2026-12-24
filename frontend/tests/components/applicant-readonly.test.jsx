import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { screen } from '@testing-library/react';
import { renderWithToast } from './helpers.jsx';

vi.mock('../../src/api/recruitmentApi', () => ({
  recruitmentApi: {
    getApplicantNotes: vi.fn().mockResolvedValue({ data: [] }),
    getApplicantEmails: vi.fn().mockResolvedValue({ data: [] }),
    getApplicantInterviews: vi.fn().mockResolvedValue({ data: [] }),
    getRejectionEmailPreview: vi.fn().mockResolvedValue({ data: {} }),
  },
}));
vi.mock('../../src/components/EmployeeSelect', () => ({ default: () => null }));

import { ApplicantDetailModal } from '../../src/modules/recruitment/ApplicantDetailModal';

const base = {
  name: 'A1', applicant_name: 'Cand One', email_id: 'c@x.com', phone_number: '1',
  job_title: 'J', resume_attachment: '/files/cv.pdf',
};
const open = (applicant) => renderWithToast(<ApplicantDetailModal isOpen onClose={() => {}} applicant={applicant} />);

describe('ApplicantDetailModal read-only (interviewer) mode', () => {
  it('shows profile and CV but no HR controls', () => {
    open({ ...base, read_only: true });
    expect(screen.getByText('Cand One')).toBeInTheDocument();
    expect(screen.getByText('Preview')).toBeInTheDocument();
    for (const t of ['Pipeline Progress', 'Emails Sent & Communications', 'Current Stage', 'Replace', 'Clear', 'Reject', 'Talent Pool / Bench']) {
      expect(screen.queryByText(t)).toBeNull();
    }
  });

  it('staff view keeps the HR controls', () => {
    open({ ...base, stage: 'Replied', status: 'Replied', pipeline_stage: 'shortlisted' });
    for (const t of ['Pipeline Progress', 'Current Stage', 'Replace', 'Clear', 'Reject']) {
      expect(screen.getAllByText(t).length).toBeGreaterThan(0);
    }
  });
});
