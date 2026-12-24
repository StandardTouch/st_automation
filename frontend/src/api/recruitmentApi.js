import { callApi } from './client';

export const recruitmentApi = {
  getOverview: () => callApi('st_automation.api.recruitment.get_recruitment_overview', {}, 'GET'),
  
  getPipeline: (jobOpening, search, company) =>
    callApi('st_automation.api.recruitment.get_pipeline', { job_opening: jobOpening, search, company }, 'GET'),
  
  shortlistAndNotify: (applicantId, notes) => 
    callApi('st_automation.api.recruitment.shortlist_and_notify', { applicant_id: applicantId, notes }),
  
  getAvailableSlots: (token) => 
    callApi('st_automation.api.recruitment.get_available_slots', { token }, 'GET'),
  
  bookSlot: (token, slotDatetime, interviewer) => 
    callApi('st_automation.api.recruitment.book_slot', { token, slot_datetime: slotDatetime, interviewer }),
  
  getMyInterviews: () => 
    callApi('st_automation.api.recruitment.get_my_interviews', {}, 'GET'),
  
  submitFeedback: (interviewId, rating, recommendation, comments, scorecard, conflictExplanation) => 
    callApi('st_automation.api.recruitment.submit_interview_feedback', {
      interview_id: interviewId,
      rating,
      recommendation,
      comments,
      scorecard,
      conflict_explanation: conflictExplanation || undefined,
    }),
  
  recordDecision: (applicantId, decision, notes, salaryOffered, designation, emailSubject, emailBody, jobOpening) => 
    callApi('st_automation.api.recruitment.record_decision', {
      applicant_id: applicantId,
      decision,
      notes,
      salary_offered: salaryOffered,
      designation,
      email_subject: emailSubject,
      email_body: emailBody,
      job_opening: jobOpening,
    }),

  getOnboardingOptions: (applicantId, offerName) =>
    callApi('st_automation.api.recruitment.get_onboarding_options', { applicant_id: applicantId || undefined, offer_name: offerName || undefined }, 'GET'),

  onboardCandidate: (applicantId, options = {}) =>
    callApi('st_automation.api.recruitment.onboard_candidate', {
      applicant_id: applicantId,
      assign_leaves: options.assign_leaves === false ? 0 : 1,
      create_user: options.create_user === false ? 0 : 1,
      assign_department: options.assign_department === false ? 0 : 1,
      leave_policy: options.leave_policy,
    }),

  acceptOffer: (offerName, fileUrl) =>
    callApi('st_automation.api.recruitment.accept_offer', { offer_name: offerName, file_url: fileUrl || undefined }),

  attachSignedContract: (applicantId, fileUrl) =>
    callApi('st_automation.api.recruitment.attach_signed_contract', { applicant_id: applicantId, file_url: fileUrl }),

  removeSignedContract: (applicantId) =>
    callApi('st_automation.api.recruitment.remove_signed_contract', { applicant_id: applicantId }),

  getRejectionEmailPreview: (applicantId) =>
    callApi('st_automation.api.recruitment.get_rejection_email_preview', { applicant_id: applicantId }, 'GET'),

  attachResume: (applicantId, resumeAttachment) =>
    callApi('st_automation.api.recruitment.attach_resume', { applicant_id: applicantId, resume_attachment: resumeAttachment }),

  getApplicantNotes: (applicantId) =>
    callApi('st_automation.api.recruitment.get_applicant_notes', { applicant_id: applicantId }, 'GET'),

  getApplicantEmails: (applicantId) =>
    callApi('st_automation.api.recruitment.get_applicant_emails', { applicant_id: applicantId }, 'GET'),
  
  quickAddApplicant: (data) => 
    callApi('st_automation.api.recruitment.quick_add_applicant', data),
  
  getJobOpenings: (company) =>
    callApi('st_automation.api.recruitment.get_job_openings', { company }, 'GET'),

  getApplicant: (applicant_id) =>
    callApi('st_automation.api.recruitment.get_applicant_details', { applicant_id }, 'GET'),

  getActiveCandidates: (company) =>
    callApi('st_automation.api.recruitment.get_active_candidates', { company }, 'GET'),

  getDepartments: (company) =>
    callApi('st_automation.api.recruitment.get_departments', { company }, 'GET'),

  createJobOpening: (jobTitle, company, department, vacancies, publish) =>
    callApi('st_automation.api.recruitment.create_job_opening', {
      job_title: jobTitle,
      company,
      department,
      vacancies,
      publish,
    }),
  
  updateJobOpening: (jobName, fields) =>
    callApi('st_automation.api.recruitment.update_job_opening', { job_name: jobName, job_opening_id: jobName, ...fields }),

  updateInterview: (interviewId, fields) =>
    callApi('st_automation.api.recruitment.update_interview', { interview_id: interviewId, ...fields }),

  cancelInterview: (interviewId) =>
    callApi('st_automation.api.recruitment.cancel_interview', { interview_id: interviewId }),

  toggleJobOpening: (jobOpeningId, publish) => 
    callApi('st_automation.api.recruitment.toggle_job_opening', { job_opening_id: jobOpeningId, publish }),

  deleteJobOpening: (jobName) =>
    callApi('st_automation.api.recruitment.delete_job_opening', { job_name: jobName }),
};
