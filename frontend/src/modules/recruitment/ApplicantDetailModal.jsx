import React, { useState, useEffect, useRef } from 'react';
import { 
  Mail, Phone, Calendar, Briefcase, FileText, Send, 
  CheckCircle, Clock, Copy, Check, Star, AlertCircle, 
  ExternalLink, UserCheck, ShieldAlert, Users, Video, RefreshCcw, MessageSquare,
  Eye, EyeOff, Trash2, Upload, X
} from 'lucide-react';
import { SlideOver } from '../../components/common/SlideOver';
import { Badge } from '../../components/common/Badge';
import { Button } from '../../components/common/Button';
import { formatDate, formatDateTime, callApi, uploadFile } from '../../api/client';
import { formatRatingSummary } from './KanbanBoard';
import { FeedbackCard, InterviewAgenda } from './FeedbackDetail';
import { NotesTimeline } from './NotesTimeline';
import { recruitmentApi } from '../../api/recruitmentApi';
import { useToast } from '../../components/common/Toast';
import EmployeeSelect from '../../components/EmployeeSelect';
import { DateInput } from '../../components/common/DateInput';
import { confirmAction } from '../../components/common/ConfirmDialog';
import { OnboardDialog } from './OnboardDialog';
import { AcceptOfferDialog } from './AcceptOfferDialog';

// "24 Dec" (with the year when it is not this year). Server times look like "2026-12-24 13:02:38.006213".
export function shortStageDate(value) {
  if (!value) return '';
  const d = new Date(String(value).slice(0, 19).replace(' ', 'T'));
  if (Number.isNaN(d.getTime())) return '';
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', ...(sameYear ? {} : { year: 'numeric' }) });
}

export function ApplicantDetailModal({
  reloadKey,
  isOpen,
  onClose,
  applicant,
  onShortlist,
  onDecision,
  jobOpenings = [],
  onRefresh,
  onResumeAttached,
  isActionLoading,
  initialSchedulingOpen = false,
  onOpenFeedback,
}) {
  const { addToast } = useToast();
  const [copied, setCopied] = useState(false);
  const [decisionNotes, setDecisionNotes] = useState('');
  const [isDecisionOpen, setIsDecisionOpen] = useState(false);
  const [selectedDecision, setSelectedDecision] = useState(null);
  // Reconsidering a benched candidate: 'same' = back to where they were benched from, 'new' = a copy starts in Applied.
  const [reconsiderMode, setReconsiderMode] = useState('same');
  const [reconsiderOpening, setReconsiderOpening] = useState('');
  // Notes typed for one candidate must never show up for the next one: clear the decision dialog
  // whenever the candidate changes or the panel closes (not only after a successful submit).
  useEffect(() => {
    setDecisionNotes('');
    setIsDecisionOpen(false);
    setSelectedDecision(null);
    setReconsiderMode('same');
    setReconsiderOpening('');
  }, [applicant?.name, isOpen]);

  // 3-Round Interview State. `initialSchedulingOpen` lets the Kanban card's
  // "Schedule Interview" button (Replied column) jump straight into the
  // scheduling form instead of landing on the general profile first —
  // previously the only way to reach this was open profile -> find
  // "Schedule Now" -> click it, a two-step detour for the single most
  // common action on a shortlisted candidate.
  const [isSchedulingOpen, setIsSchedulingOpen] = useState(initialSchedulingOpen);
  useEffect(() => {
    if (isOpen) setIsSchedulingOpen(initialSchedulingOpen);
  }, [isOpen, applicant?.name, initialSchedulingOpen]);
  const [interviewRound, setInterviewRound] = useState(1);
  const [selectedInterviewers, setSelectedInterviewers] = useState([]);
  const [interviewTime, setInterviewTime] = useState('');
  const [isScheduling, setIsScheduling] = useState(false);

  // Clear or reset interviewers only when applicant changes
  useEffect(() => {
    setSelectedInterviewers([]);
    setInterviewTime('');
    setInterviewEmailPreview((prev) => ({ ...prev, notes: '' })); // agenda typed for one candidate stays with that candidate
  }, [applicant?.name]);

  const [showResumePreview, setShowResumePreview] = useState(false);
  useEffect(() => {
    setShowResumePreview(false);
  }, [applicant?.name, isOpen]);

  const [interviewEmailPreview, setInterviewEmailPreview] = useState({ subject: '', notes: '' });
  useEffect(() => {
    if (applicant) {
      const roundLabels = { 1: 'Round 1 (Initial)', 2: 'Round 2 (Technical)', 3: 'Round 3 (Final/Managerial)' };
      const roundName = roundLabels[interviewRound] || `Round ${interviewRound}`;
      setInterviewEmailPreview((prev) => ({
        ...prev,
        subject: `Interview Scheduled: ${roundName} with ${applicant.applicant_name}`
      }));
    }
  }, [applicant?.applicant_name, interviewRound]);

  const [scheduledInterviews, setScheduledInterviews] = useState([]);
  // Editing a scheduled interview: { id, time, interviewers } or null
  const [editingInterview, setEditingInterview] = useState(null);
  const [isSavingInterview, setIsSavingInterview] = useState(false);

  const toLocalInput = (iso) => (iso ? String(iso).slice(0, 16) : '');

  const startEditInterview = (iv) => {
    setEditingInterview({
      id: iv.name,
      time: toLocalInput(iv.scheduled_on),
      interviewers: (iv.interviewer_employees || []).filter(Boolean),
    });
  };

  const saveInterviewEdit = async () => {
    if (!editingInterview) return;
    if (!editingInterview.time) { addToast('Please select a date and time.', 'error'); return; }
    if (!editingInterview.interviewers.length) { addToast('Please select at least one interviewer.', 'error'); return; }
    setIsSavingInterview(true);
    try {
      const res = await recruitmentApi.updateInterview(editingInterview.id, {
        scheduled_time: editingInterview.time,
        interviewers: JSON.stringify(editingInterview.interviewers),
      });
      addToast(res.message || 'Interview updated.', 'success');
      setEditingInterview(null);
      loadInterviews();
      onRefresh && onRefresh();
    } catch (err) {
      addToast(err.message || 'Failed to update interview', 'error');
    } finally {
      setIsSavingInterview(false);
    }
  };

  const cancelInterview = async (iv) => {
    if (!(await confirmAction({ title: 'Cancel interview?', message: `Cancel interview ${iv.name}? This cannot be undone.`, confirmLabel: 'Cancel interview', cancelLabel: 'Keep interview', tone: 'danger' }))) return;
    try {
      const res = await recruitmentApi.cancelInterview(iv.name);
      addToast(res.message || 'Interview cancelled.', 'success');
      setEditingInterview(null);
      loadInterviews();
      onRefresh && onRefresh();
    } catch (err) {
      addToast(err.message || 'Failed to cancel interview', 'error');
    }
  };
  const [isLoadingInterviews, setIsLoadingInterviews] = useState(false);

  // Reload every time the drawer opens, not only when the applicant changes:
  // reopening the same candidate used to show the previously cached interviews.
  useEffect(() => {
    if (isOpen && applicant?.name) {
      setScheduledInterviews([]);
      loadInterviews();
    }
  }, [isOpen, applicant?.name, reloadKey]);

  const loadInterviews = async () => {
    setIsLoadingInterviews(true);
    try {
      const res = await callApi('st_automation.api.recruitment.get_applicant_interviews', { applicant_id: applicant.name }, 'GET');
      setScheduledInterviews(res.data || []);
    } catch (err) {
      console.error('Failed to load interviews', err);
    } finally {
      setIsLoadingInterviews(false);
    }
  };

  // Emails already sent to this candidate (shown so HR can see what went out).
  const [sentEmails, setSentEmails] = useState([]);
  const [expandedEmail, setExpandedEmail] = useState(null);
  const emailsForRef = useRef(null);
  const loadEmails = async () => {
    const forName = applicant.name;
    emailsForRef.current = forName;
    try {
      const res = await recruitmentApi.getApplicantEmails(forName);
      // A slow answer for the previous candidate must not show on the current one.
      if (emailsForRef.current !== forName) return;
      setSentEmails(res.data || []);
    } catch (err) {
      console.error('Failed to load emails', err);
    }
  };
  useEffect(() => {
    if (isOpen && applicant?.name) {
      setSentEmails([]);
      setExpandedEmail(null);
      if (!applicant.read_only) {
        loadEmails();
      }
    }
  }, [isOpen, applicant?.name, applicant?.stage, applicant?.read_only]);

  // Notes and decisions HR typed in the shortlist / select / bench / reject dialogs, by stage.
  const [stageNotes, setStageNotes] = useState([]);
  useEffect(() => {
    setStageNotes([]);
    if (!isOpen || !applicant?.name || applicant.read_only) return undefined;
    let cancelled = false;
    recruitmentApi.getApplicantNotes(applicant.name)
      .then((res) => { if (!cancelled) setStageNotes(res.data || []); })
      .catch((err) => console.error('Failed to load notes', err));
    return () => { cancelled = true; };
  }, [isOpen, applicant?.name, applicant?.stage]);

  // Editable rejection email (subject + body), loaded when Reject is chosen.
  const [rejectEmail, setRejectEmail] = useState({ to: '', subject: '', body: '' });
  const [isLoadingRejectEmail, setIsLoadingRejectEmail] = useState(false);
  const [sendRejectEmail, setSendRejectEmail] = useState(true);

  // Resume upload and management for candidates.
  const [isUploadingResume, setIsUploadingResume] = useState(false);
  const [isRemovingResume, setIsRemovingResume] = useState(false);
  const [resumeError, setResumeError] = useState('');
  const resumeFileInputRef = useRef(null);

  const handleResumeUpload = async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!file) return;
    if (!/\.(pdf|doc|docx)$/i.test(file.name)) { setResumeError('Only PDF, DOC or DOCX files are allowed.'); return; }
    if (file.size > 5 * 1024 * 1024) { setResumeError('Resume must be 5MB or smaller.'); return; }
    setResumeError('');
    setIsUploadingResume(true);
    try {
      const uploaded = await uploadFile(file, { isPrivate: false, doctype: 'Job Applicant', docname: applicant.name });
      const res = await recruitmentApi.attachResume(applicant.name, uploaded.file_url);
      addToast(res.message || 'Resume attached.', 'success');
      // Parent refetches the applicant so the new resume renders from props.
      onResumeAttached && onResumeAttached(applicant.name);
      onRefresh && onRefresh();
    } catch (err) {
      setResumeError(err.message || 'Failed to upload resume');
    } finally {
      setIsUploadingResume(false);
    }
  };

  const handleRemoveResume = async () => {
    if (!applicant?.name) return;
    const confirmed = await confirmAction({
      title: 'Remove resume?',
      message: 'Are you sure you want to remove the attached resume?',
      confirmLabel: 'Remove resume',
      tone: 'danger',
    });
    if (!confirmed) return;

    setIsRemovingResume(true);
    try {
      const res = await callApi('st_automation.api.recruitment.remove_resume', {
        applicant_id: applicant.name,
      });
      addToast(res.message || 'Resume removed.', 'success');
      setShowResumePreview(false);
      onResumeAttached && onResumeAttached(applicant.name);
      onRefresh && onRefresh();
    } catch (err) {
      addToast(err.message || 'Failed to remove resume', 'error');
    } finally {
      setIsRemovingResume(false);
    }
  };

  const [isOfferLetterOpen, setIsOfferLetterOpen] = useState(false);
  const offerFileInputRef = useRef(null);
  const schedulingRef = useRef(false); // blocks a double click from scheduling the round twice
  const decisionSentRef = useRef(false); // blocks a double click from sending the same decision twice
  const sendingOfferRef = useRef(false); // blocks a double click from sending the offer twice
  const [offerEmail, setOfferEmail] = useState({ subject: '', body: '' });
  const [useExistingAttachment, setUseExistingAttachment] = useState(false);
  // The offer letter already attached to this candidate's Job Offer (never the resume).
  const [offerFileOnRecord, setOfferFileOnRecord] = useState(null);

  useEffect(() => {
    if (!isOfferLetterOpen || !applicant) return undefined;
    let cancelled = false;
    setOfferFileOnRecord(null);
    callApi('st_automation.api.recruitment.get_applicant_details', { applicant_id: applicant.name }, 'GET')
      .then((res) => {
        if (cancelled) return;
        const file = res.data?.offer_letter_file || null;
        setOfferFileOnRecord(file);
        setUseExistingAttachment(Boolean(file));
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [isOfferLetterOpen, applicant?.name]);

  useEffect(() => {
    if (isOfferLetterOpen && applicant) {
      const role = applicant.job_opening_title || applicant.job_title || 'this role';
      setOfferEmail({
        subject: `Offer of Employment — ${role} at Standard Touch`,
        body: `Dear ${applicant.applicant_name},\n\nCongratulations! We're delighted to offer you the position of ${role} at Standard Touch.\n\nPlease find your formal offer letter attached to this email. Simply reply directly to this email to let us know if you accept, or if you have any questions about the offer.\n\nNote: This offer is valid for 72 hours from the time of this email. We kindly request your response within this timeframe.\n\nWe look forward to hearing from you!\n\nStandard Touch Recruitment Team`
      });
    }
  }, [isOfferLetterOpen, applicant]);
  const [offerLetterFile, setOfferLetterFile] = useState(null);
  const [isSendingOffer, setIsSendingOffer] = useState(false);
  const [isOnboardOpen, setIsOnboardOpen] = useState(false);
  const [isAcceptOpen, setIsAcceptOpen] = useState(false);
  // Board cards do not carry the dates; the profile loads them. Keyed by candidate so a stale answer never shows on the next one.
  const [fetchedDates, setFetchedDates] = useState({ name: null, dates: null });
  useEffect(() => {
    if (!isOpen || !applicant?.name || applicant.read_only || applicant.stage_dates) return undefined;
    let cancelled = false;
    callApi('st_automation.api.recruitment.get_applicant_details', { applicant_id: applicant.name }, 'GET')
      .then((res) => { if (!cancelled) setFetchedDates({ name: applicant.name, dates: res.data?.stage_dates || null }); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [isOpen, applicant?.name, applicant?.pipeline_stage, applicant?.read_only, applicant?.stage_dates]);
  const [isUploadingContract, setIsUploadingContract] = useState(false);
  const [contractError, setContractError] = useState('');

  if (!applicant) return null;

  const handleContractUpload = async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!file || isUploadingContract) return;
    if (!/\.(pdf|doc|docx|png|jpe?g)$/i.test(file.name)) { setContractError('Use a PDF, Word document or image.'); return; }
    if (file.size > 10 * 1024 * 1024) { setContractError('The file must be 10MB or smaller.'); return; }
    setContractError('');
    setIsUploadingContract(true);
    try {
      const uploaded = await uploadFile(file, { isPrivate: true, doctype: 'Job Applicant', docname: applicant.name });
      const res = await recruitmentApi.attachSignedContract(applicant.name, uploaded.file_url);
      addToast(res.message || 'Signed contract saved.', 'success');
      onResumeAttached && onResumeAttached(applicant.name);
      onRefresh && onRefresh();
    } catch (err) {
      setContractError(err.message || 'Failed to upload the signed contract');
    } finally {
      setIsUploadingContract(false);
    }
  };

  const handleRemoveContract = async () => {
    if (!(await confirmAction({ title: 'Remove signed contract?', message: 'The file is detached from this candidate.', confirmLabel: 'Remove', tone: 'danger' }))) return;
    try {
      const res = await recruitmentApi.removeSignedContract(applicant.name);
      addToast(res.message || 'Signed contract removed.', 'success');
      onResumeAttached && onResumeAttached(applicant.name);
      onRefresh && onRefresh();
    } catch (err) {
      setContractError(err.message || 'Failed to remove the signed contract');
    }
  };

  // The candidate said yes (by email or in person). Optionally keeps the signed contract in the same step.
  const handleAcceptOffer = async (file) => {
    let fileUrl;
    if (file) {
      const uploaded = await uploadFile(file, { isPrivate: true, doctype: 'Job Applicant', docname: applicant.name });
      fileUrl = uploaded.file_url;
    }
    const res = await recruitmentApi.acceptOffer(applicant.offer.name, fileUrl);
    addToast(res.message || 'Offer marked as accepted.', 'success');
    setIsAcceptOpen(false);
    onResumeAttached && onResumeAttached(applicant.name);
    onRefresh && onRefresh();
  };

  const handleOnboard = async (options) => {
    try {
      const res = await recruitmentApi.onboardCandidate(applicant.name, options);
      addToast(res.message || 'Successfully onboarded as Employee!', res.data?.warnings?.length ? 'warning' : 'success');
      setIsOnboardOpen(false);
      onRefresh && onRefresh();
      onClose();
    } catch (err) {
      addToast(err.message || 'Failed to onboard candidate', 'error');
    }
  };

  const handleTriggerDecision = (type) => {
    decisionSentRef.current = false;
    setDecisionNotes('');
    setReconsiderMode('same');
    setReconsiderOpening('');
    setSelectedDecision(type);
    setIsDecisionOpen(true);
    if (type === 'Reject') {
      setSendRejectEmail(true);
      setIsLoadingRejectEmail(true);
      recruitmentApi.getRejectionEmailPreview(applicant.name)
        .then((res) => setRejectEmail(res.data || { to: '', subject: '', body: '' }))
        .catch(() => setRejectEmail({ to: '', subject: '', body: '' }))
        .finally(() => setIsLoadingRejectEmail(false));
    }
  };

  const confirmDecision = () => {
    if (selectedDecision && !decisionSentRef.current) {
      if (selectedDecision === 'Reject' && sendRejectEmail && (!rejectEmail.subject.trim() || !rejectEmail.body.trim())) {
        addToast('Rejection email subject and message cannot be empty.', 'error');
        return;
      }
      const isReject = selectedDecision === 'Reject';
      const isReconsider = selectedDecision === 'Reconsider';
      if (isReconsider && reconsiderMode === 'new' && !reconsiderOpening) {
        addToast('Please choose the job opening for the new application.', 'error');
        return;
      }
      decisionSentRef.current = true;
      onDecision(
        applicant.name, isReconsider && reconsiderMode === 'new' ? 'ReconsiderNew' : selectedDecision, decisionNotes,
        isReject && sendRejectEmail ? rejectEmail.subject : undefined,
        isReject && sendRejectEmail ? rejectEmail.body : undefined,
        isReconsider && reconsiderMode === 'new' ? reconsiderOpening : undefined,
      );
      setIsDecisionOpen(false);
      setDecisionNotes('');
    }
  };

  const handleSendOfferLetter = async () => {
    // State updates are async: a fast double click would otherwise send the offer twice.
    if (sendingOfferRef.current) return;
    sendingOfferRef.current = true;
    setIsSendingOffer(true);
    try {
      let fileUrlToSend = null;
      if (useExistingAttachment && offerFileOnRecord) {
        fileUrlToSend = offerFileOnRecord.file_url;
      } else if (offerLetterFile) {
        // Upload file privately without linking to Job Applicant doctype,
        // so it never overwrites Job Applicant.resume_attachment!
        const uploaded = await uploadFile(offerLetterFile, {
          isPrivate: true,
        });
        fileUrlToSend = uploaded.file_url;
      } else {
        addToast('Please select or upload an offer letter file.', 'error');
        sendingOfferRef.current = false;
        setIsSendingOffer(false);
        return;
      }

      const res = await callApi('st_automation.api.recruitment.send_offer_letter', {
        applicant_id: applicant.name,
        file_url: fileUrlToSend,
        subject: offerEmail.subject,
        message: offerEmail.body,
      });
      addToast(res.message, 'success');
      setIsOfferLetterOpen(false);
      setOfferLetterFile(null);
      if (offerFileInputRef.current) offerFileInputRef.current.value = '';
      loadEmails();
      onRefresh && onRefresh();
    } catch (err) {
      addToast(err.message || 'Failed to send offer letter', 'error');
    } finally {
      sendingOfferRef.current = false;
      setIsSendingOffer(false);
    }
  };

  const handleScheduleInterview = async () => {
    if (!selectedInterviewers || selectedInterviewers.length === 0) {
      addToast('Please select at least one interviewer.', 'error');
      return;
    }
    if (!interviewTime) {
      addToast('Please select a scheduled date and time.', 'error');
      return;
    }
    
    if (schedulingRef.current) return;
    schedulingRef.current = true;
    setIsScheduling(true);
    try {
      const res = await callApi('st_automation.api.recruitment.schedule_interview_round', {
        applicant_id: applicant.name,
        round_number: interviewRound,
        interviewers: JSON.stringify(selectedInterviewers),
        scheduled_time: interviewTime,
        custom_subject: interviewEmailPreview.subject,
        custom_notes: interviewEmailPreview.notes,
      });
      addToast(res.message || 'Interview scheduled and calendar invites sent!', 'success');
      setIsSchedulingOpen(false);
      setInterviewEmailPreview((prev) => ({ ...prev, notes: '' }));
      setSelectedInterviewers([]);
      setInterviewTime('');
      loadInterviews();
      loadEmails();
      onRefresh && onRefresh();
    } catch (err) {
      addToast(err.message || 'Failed to schedule interview', 'error');
    } finally {
      schedulingRef.current = false;
      setIsScheduling(false);
    }
  };

  // Interviewers (non-staff) get a trimmed profile flagged read_only by the API.
  const readOnly = !!applicant.read_only;

  return (
    <SlideOver
      isOpen={isOpen}
      onClose={onClose}
      title={applicant.applicant_name}
      subtitle={applicant.job_opening_title || applicant.job_title || 'Applicant Profile'}
      width="max-w-4xl"
    >
      <div className="space-y-6 pb-24">
        {/* Candidate Stage Progress Bar */}
        {!readOnly && (() => {
          const STEPS = [
            { id: 'applied', label: 'Applied' },
            { id: 'shortlisted', label: 'Shortlisted' },
            { id: 'interview_scheduled', label: 'Interview' },
            { id: 'interview_completed', label: 'Reviewed' },
            { id: 'selected', label: 'Selected' },
            { id: 'offer_sent', label: 'Offer Sent' },
            { id: 'offer_accepted', label: 'Accepted' },
            { id: 'hired', label: 'Hired' },
          ];
          const stage = applicant.pipeline_stage || (applicant.stage === 'Accepted' ? 'selected' : applicant.stage === 'Replied' ? 'shortlisted' : 'applied');
          const isArchived = stage === 'rejected' || stage === 'bench';
          const dates = applicant.stage_dates || (fetchedDates.name === applicant.name ? fetchedDates.dates : null);
          const stepDate = (id) => shortStageDate(dates?.[id]);
          const activeIdx = STEPS.findIndex((s) => s.id === stage);
          return (
            <div className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-2xl p-4 shadow-sm">
              <div className="flex items-center justify-between gap-2 mb-3">
                <span className="text-xs font-bold uppercase tracking-wider text-gray-500 dark:text-slate-400">
                  Pipeline Progress
                </span>
                {isArchived && (
                  <Badge variant={stage === 'rejected' ? 'danger' : 'warning'}>
                    {stage === 'rejected' ? 'Rejected' : 'Talent Pool / Bench'}
                  </Badge>
                )}
              </div>
              <div className="flex items-center justify-between gap-1 overflow-x-auto pb-1">
                {STEPS.map((step, idx) => {
                  const done = !isArchived && activeIdx > idx;
                  const current = !isArchived && activeIdx === idx;
                  return (
                    <React.Fragment key={step.id}>
                      <div className="flex flex-col items-center min-w-[64px] shrink-0">
                        <div
                          className={`h-6 w-6 rounded-full flex items-center justify-center text-xs font-bold border transition-colors ${
                            done
                              ? 'bg-emerald-500 border-emerald-500 text-white'
                              : current
                              ? 'bg-brand-red border-brand-red text-white ring-4 ring-brand-red/15'
                              : 'bg-gray-100 dark:bg-slate-900 border-gray-300 dark:border-slate-600 text-gray-400 dark:text-slate-500'
                          }`}
                        >
                          {done ? '✓' : idx + 1}
                        </div>
                        <span
                          className={`mt-1.5 text-[11px] font-semibold text-center leading-tight ${
                            done || current
                              ? 'text-gray-900 dark:text-slate-100'
                              : 'text-gray-400 dark:text-slate-500'
                          }`}
                        >
                          {step.label}
                        </span>
                        {(done || current) && stepDate(step.id) && (
                          <span data-testid={`step-date-${step.id}`} className="mt-0.5 text-[10px] leading-tight text-gray-500 dark:text-slate-400">
                            {stepDate(step.id)}
                          </span>
                        )}
                      </div>
                      {idx < STEPS.length - 1 && (
                        <div
                          className={`h-0.5 flex-1 min-w-[12px] -mt-4 rounded-full ${
                            done ? 'bg-emerald-500' : 'bg-gray-200 dark:bg-slate-700'
                          }`}
                        />
                      )}
                    </React.Fragment>
                  );
                })}
              </div>
            </div>
          );
        })()}

        {/* Top Info Bar */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-2xl p-4 shadow-sm">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-xl bg-gray-100 text-gray-700 border border-gray-200 dark:bg-slate-800 dark:border-slate-700">
              <Mail className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <span className="text-label font-semibold text-gray-500 dark:text-slate-400 block">Email Address</span>
              <span className="text-sm font-bold text-gray-900 dark:text-slate-50 truncate block">{applicant.email_id || 'N/A'}</span>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <div className="p-2 rounded-xl bg-cyan-50 text-cyan-600 border border-cyan-100">
              <Phone className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <span className="text-label font-semibold text-gray-500 dark:text-slate-400 block">Phone</span>
              <span className="text-sm font-bold text-gray-900 dark:text-slate-50 truncate block">{applicant.phone_number || 'N/A'}</span>
            </div>
          </div>

          {!readOnly && (
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-xl bg-purple-50 text-purple-600 border border-purple-100">
              <Calendar className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <span className="text-label font-semibold text-gray-500 dark:text-slate-400 block">Current Stage</span>
              <Badge variant="primary">{({ applied: 'Applied', shortlisted: 'Shortlisted', interview_scheduled: 'Interview Scheduled', interview_completed: 'Interview Completed', selected: 'Selected', offer_sent: 'Offer Sent', offer_accepted: 'Offer Accepted', hired: 'Hired', bench: 'Talent Pool / Bench', rejected: 'Rejected' })[applicant.pipeline_stage] || ({ Open: 'Applied', Replied: 'Shortlisted' })[applicant.stage || applicant.status] || applicant.stage || applicant.status}</Badge>
            </div>
          </div>
          )}
        </div>

        {/* Rejection reason */}
        {/* The Notes & Decisions card already shows the reason when it is there; keep this as the fallback. */}
        {!readOnly && applicant.stage === 'Rejected' && !stageNotes.some((n) => n.stage === 'Rejected') && (
          <div className="bg-rose-50 dark:bg-rose-500/10 border border-rose-200 dark:border-rose-500/30 rounded-2xl p-4">
            <span className="text-caption font-bold text-rose-700 dark:text-rose-300 block mb-1">Reason for rejection</span>
            <p className="text-sm text-gray-900 dark:text-slate-50 whitespace-pre-wrap">{applicant.rejection_reason || 'No reason was recorded.'}</p>
          </div>
        )}

        {!readOnly && <NotesTimeline entries={stageNotes} />}

        {/* Emails sent to candidate & Communications: only when there is something to show. */}
        {!readOnly && sentEmails.length > 0 && (
        <div className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-2xl p-5 shadow-sm space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-gray-900 dark:text-slate-50 flex items-center gap-2">
              <Mail className="h-4 w-4 text-brand-red" />
              <span>Emails Sent &amp; Communications</span>
              <span className="text-xs font-bold text-brand-grey bg-gray-100 dark:bg-slate-700 px-2 py-0.5 rounded-full">
                {sentEmails.length}
              </span>
            </h3>
            <button
              type="button"
              onClick={loadEmails}
              className="text-xs font-semibold text-gray-500 hover:text-brand-red flex items-center gap-1 transition-colors cursor-pointer"
              title="Refresh emails"
            >
              <RefreshCcw className="h-3 w-3" />
              <span>Refresh</span>
            </button>
          </div>

          <div className="space-y-2.5">
              {sentEmails.map((em) => (
                <div key={em.name} className="rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50/80 dark:bg-slate-900/60 p-3.5 space-y-2">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <span className="text-sm font-bold text-gray-900 dark:text-slate-50 block truncate">{em.subject}</span>
                      <span className="text-xs text-gray-500 dark:text-slate-400 block mt-0.5">
                        To <span className="font-semibold text-gray-700 dark:text-slate-300">{em.recipients}</span> · {formatDateTime(em.creation)}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setExpandedEmail(expandedEmail === em.name ? null : em.name)}
                      className="inline-flex items-center gap-1 text-xs font-bold text-accent hover:text-accent-hover transition-colors shrink-0 px-2.5 py-1 rounded-lg border border-accent/20 hover:bg-accent/10 cursor-pointer"
                    >
                      <Eye className="h-3.5 w-3.5" />
                      <span>{expandedEmail === em.name ? 'Hide Preview' : 'Preview Email'}</span>
                    </button>
                  </div>
                  {expandedEmail === em.name && (
                    <div className="mt-2.5 pt-3 border-t border-gray-200 dark:border-slate-700">
                      <div className="text-xs text-gray-500 dark:text-slate-400 mb-1.5 font-semibold">Email Content Preview:</div>
                      {/* Sandboxed (no scripts): the body is HTML written by HR or a template. */}
                      <iframe
                        title={`Email: ${em.subject}`}
                        sandbox=""
                        srcDoc={em.content}
                        className="w-full h-72 bg-white rounded-xl border border-gray-200 dark:border-slate-700"
                      />
                      {em.attachments?.length > 0 && (
                        <div className="mt-2 text-xs text-gray-600 dark:text-slate-300">
                          Attachments: {em.attachments.join(', ')}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </div>
        </div>
        )}

        {/* Existing Scheduled Interviews */}
        {scheduledInterviews.length > 0 && (
          <div className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-2xl p-5 shadow-sm">
            <h3 className="text-sm font-bold text-gray-900 dark:text-slate-50 flex items-center gap-2 mb-4">
              <Calendar className="h-4 w-4 text-brand-red" />
              Scheduled Interviews
            </h3>
            <div className="space-y-3">
              {scheduledInterviews.map((iv) => (
                <div key={iv.name} className="flex flex-col p-4 rounded-xl bg-gray-50 dark:bg-slate-900 border border-gray-100 dark:border-slate-700 space-y-3">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div>
                      <span className="text-sm font-bold text-gray-900 dark:text-slate-50 block">{iv.name}</span>
                      <span className="text-label text-gray-500 dark:text-slate-400 mt-0.5 block flex items-center gap-1">
                        <Clock className="h-3 w-3" />
                        {formatDateTime(iv.scheduled_on)}
                      </span>
                    </div>
                    <div className="flex items-center gap-4 text-right">
                      <div>
                        <span className="text-caption font-bold text-gray-400 dark:text-slate-500 block mb-0.5">Interviewers</span>
                        <div className="text-label font-semibold text-gray-800 dark:text-slate-100 mb-1 max-w-[220px]">
                          {(iv.interviewer_names && iv.interviewer_names.length ? iv.interviewer_names : iv.interviewers || []).join(', ') || 'Not assigned'}
                        </div>
                        <div className="flex -space-x-2 justify-end">
                          {iv.interviewers?.map((emp, i) => (
                            <div key={i} className="w-6 h-6 rounded-full bg-brand-red text-white flex items-center justify-center text-caption font-bold border-2 border-white ring-1 ring-gray-100" title={emp}>
                              {emp.substring(0, 2).toUpperCase()}
                            </div>
                          ))}
                        </div>
                      </div>
                      <Badge variant={['Scheduled', 'Pending'].includes(iv.status) ? 'primary' : iv.status === 'Completed' || iv.status === 'Cleared' ? 'success' : 'default'}>
                        {iv.status}
                      </Badge>
                    </div>
                  </div>
                  <InterviewAgenda text={iv.agenda} className="mt-3" />
                  {/* Actions: only while interview is pending and has no feedback */}
                  {iv.status === 'Pending' && !(iv.feedbacks && iv.feedbacks.length) && (
                    editingInterview?.id === iv.name ? (
                      <div className="space-y-3 pt-3 border-t border-gray-200 dark:border-slate-700">
                        <div>
                          <label className="block text-label font-bold text-gray-700 dark:text-slate-200 mb-1">Date & Time</label>
                          <input
                            type="datetime-local"
                            value={editingInterview.time}
                            onChange={(e) => setEditingInterview({ ...editingInterview, time: e.target.value })}
                            className="w-full bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl px-3 py-2 text-sm text-brand-black dark:text-slate-50 focus:outline-none focus:border-accent"
                          />
                        </div>
                        <div>
                          <label className="block text-label font-bold text-gray-700 dark:text-slate-200 mb-1">Interviewers</label>
                          <EmployeeSelect
                            multiple
                            value={editingInterview.interviewers}
                            onChange={(vals) => setEditingInterview({ ...editingInterview, interviewers: vals })}
                          />
                        </div>
                        <div className="flex items-center justify-end gap-2">
                          <Button variant="ghost" onClick={() => setEditingInterview(null)}>Close</Button>
                          <Button variant="primary" isLoading={isSavingInterview} onClick={saveInterviewEdit}>Save Changes</Button>
                        </div>
                      </div>
                    ) : (
                      <div className="flex flex-wrap items-center justify-end gap-2 pt-3 border-t border-gray-200 dark:border-slate-700">
                        {onOpenFeedback && (
                          <Button
                            variant="primary"
                            icon={MessageSquare}
                            onClick={() => onOpenFeedback({
                              ...iv,
                              interview_id: iv.name,
                              applicant_name: applicant.applicant_name,
                              job_title: applicant.job_opening_title || applicant.job_title
                            })}
                          >
                            Submit Feedback
                          </Button>
                        )}
                        {!readOnly && <Button variant="secondary" onClick={() => startEditInterview(iv)}>Reschedule / Edit</Button>}
                        {!readOnly && <Button variant="danger" onClick={() => cancelInterview(iv)}>Cancel Interview</Button>}
                      </div>
                    )
                  )}
                  {/* Feedbacks Section */}
                  {iv.feedbacks && iv.feedbacks.length > 0 && (
                    <div className="mt-3 pt-3 border-t border-gray-200 dark:border-slate-700 space-y-2">
                      <span className="text-caption font-bold text-gray-500 dark:text-slate-400 block mb-2">Submitted Feedbacks</span>
                      {iv.feedbacks.map((fb, fidx) => (
                        <FeedbackCard key={fidx} fb={fb} />
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Schedule 3-Round Interview Section (Shows if Shortlisted/Replied) */}
        {!readOnly && applicant.stage === 'Replied' && (
          <div className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-2xl p-5 shadow-sm">
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center gap-2">
                <div className="p-1.5 rounded-lg bg-emerald-50 text-emerald-600">
                  <Video className="h-4 w-4" />
                </div>
                <h3 className="text-sm font-bold text-gray-900 dark:text-slate-50">Schedule Interview Round</h3>
              </div>
              <Button 
                variant="ghost" 
                size="sm" 
                onClick={() => setIsSchedulingOpen(!isSchedulingOpen)}
              >
                {isSchedulingOpen ? 'Cancel Scheduling' : 'Schedule Now'}
              </Button>
            </div>

            {isSchedulingOpen && (
              <div className="space-y-4 animate-fade-in bg-gray-50 dark:bg-slate-900/50 p-4 rounded-xl border border-gray-100 dark:border-slate-700">
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-sm font-bold text-gray-700 dark:text-slate-200 mb-1.5">Interview Round</label>
                    <select
                      value={interviewRound}
                      onChange={(e) => setInterviewRound(Number(e.target.value))}
                      className="w-full bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl px-4 py-2.5 text-sm font-semibold text-gray-900 dark:text-slate-50 focus:border-accent focus:ring-brand-red outline-none"
                    >
                      <option value={1}>Round 1 (Initial Interview)</option>
                      <option value={2}>Round 2 (Technical Interview)</option>
                      <option value={3}>Round 3 (Managerial Interview)</option>
                    </select>
                  </div>

                  <div>
                    <label className="block text-sm font-bold text-gray-700 dark:text-slate-200 mb-1.5">Scheduled Date & Time *</label>
                    <DateInput
                      type="datetime-local"
                      value={interviewTime}
                      onChange={(e) => setInterviewTime(e.target.value)}
                      className="w-full bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl px-4 py-2.5 text-sm font-semibold text-gray-900 dark:text-slate-50 focus:border-accent focus:ring-brand-red outline-none"
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-sm font-bold text-gray-700 dark:text-slate-200 mb-1.5">Assign Interviewers * <span className="font-normal text-gray-400 dark:text-slate-500">(select one or more)</span></label>
                  <EmployeeSelect 
                    value={selectedInterviewers}
                    onChange={setSelectedInterviewers}
                    multiple={true}
                    className="w-full bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl px-4 py-2.5 text-sm font-semibold text-gray-900 dark:text-slate-50 focus:border-accent h-32"
                  />
                  <p className="text-caption text-gray-500 dark:text-slate-400 mt-1 flex items-center gap-1">
                    <AlertCircle className="h-3 w-3" />
                    Calendar invites (.ics) will be automatically emailed to all selected interviewers.
                  </p>
                </div>

                {/* Email Invitation Preview & Customization */}
                <div className="space-y-3 border border-gray-200 dark:border-slate-700 rounded-xl p-4 bg-gray-50 dark:bg-slate-900/50">
                  <span className="text-xs font-bold uppercase tracking-wider text-gray-500 dark:text-slate-400 block">
                    Email Invitation Preview
                  </span>
                  <div>
                    <label className="block text-label font-bold text-gray-700 dark:text-slate-200 mb-1">Email Subject</label>
                    <input
                      type="text"
                      value={interviewEmailPreview.subject}
                      onChange={(e) => setInterviewEmailPreview({ ...interviewEmailPreview, subject: e.target.value })}
                      className="w-full bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl px-3 py-2 text-sm text-gray-900 dark:text-slate-50 focus:outline-none focus:border-accent"
                    />
                  </div>
                  <div>
                    <label className="block text-label font-bold text-gray-700 dark:text-slate-200 mb-1">Optional Agenda / Instructions for Interviewers</label>
                    <textarea
                      rows={2}
                      placeholder="e.g. Focus on coding assessment and system design..."
                      value={interviewEmailPreview.notes}
                      onChange={(e) => setInterviewEmailPreview({ ...interviewEmailPreview, notes: e.target.value })}
                      className="w-full bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl p-3 text-sm text-gray-900 dark:text-slate-50 focus:outline-none focus:border-accent"
                    />
                  </div>
                </div>

                <div className="flex justify-end pt-2">
                  <Button 
                    variant="primary" 
                    icon={Calendar} 
                    isLoading={isScheduling}
                    onClick={handleScheduleInterview}
                  >
                    Confirm & Send Invites
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}



        {/* Feedback / Scorecard Summary */}
        {applicant.interview_rating_summary && (
          <div className="bg-emerald-50/50 dark:bg-emerald-500/10 border border-emerald-100 dark:border-emerald-500/30 rounded-2xl p-4 space-y-2">
            <div className="flex items-center gap-2 text-sm font-bold text-emerald-800 dark:text-emerald-300">
              <Star className="h-4 w-4 text-amber-500 fill-amber-500" />
              <span>Interviewer Feedback Summary</span>
            </div>
            <p className="text-sm text-gray-800 dark:text-slate-100 bg-white dark:bg-slate-800 p-3 rounded-xl border border-gray-200 dark:border-slate-700 shadow-sm">
              {formatRatingSummary(applicant.interview_rating_summary)}
            </p>
          </div>
        )}

        {/* Signed contract: optional, once the candidate has accepted the offer */}
        {!readOnly && ['offer_accepted', 'hired'].includes(applicant.pipeline_stage) && (
          <div className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-2xl p-5 shadow-sm space-y-3" data-testid="signed-contract">
            <h3 className="text-sm font-bold text-gray-900 dark:text-slate-50 flex items-center gap-2">
              <FileText className="h-4 w-4 text-brand-red" />
              <span>Signed Contract</span>
              <span className="text-xs font-semibold text-gray-400 dark:text-slate-500">Optional</span>
            </h3>
            {applicant.signed_contract ? (
              <div className="flex flex-wrap items-center justify-between gap-3">
                <a href={applicant.signed_contract} target="_blank" rel="noreferrer" className="text-sm font-semibold text-accent hover:text-accent-hover break-all">
                  {decodeURIComponent(applicant.signed_contract.split('/').pop() || 'Signed contract')}
                </a>
                <div className="flex items-center gap-2">
                  <label className="text-xs font-semibold px-2.5 py-1.5 rounded-lg border border-gray-200 dark:border-slate-700 cursor-pointer hover:bg-gray-50 dark:hover:bg-slate-700">
                    {isUploadingContract ? 'Replacing...' : 'Replace'}
                    <input type="file" accept=".pdf,.doc,.docx,.png,.jpg,.jpeg" className="hidden" disabled={isUploadingContract} onChange={handleContractUpload} />
                  </label>
                  <button type="button" onClick={handleRemoveContract} className="text-xs font-semibold px-2.5 py-1.5 rounded-lg border border-rose-200 text-rose-700 hover:bg-rose-50 dark:border-rose-500/30 dark:text-rose-300 dark:hover:bg-rose-500/10">
                    Remove
                  </button>
                </div>
              </div>
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-xs text-gray-500 dark:text-slate-400">{applicant.pipeline_stage === 'hired' ? 'Upload the signed copy if you have it.' : 'Upload the signed copy if you have it. You can onboard the employee without it.'}</p>
                <label className="text-xs font-bold px-3 py-1.5 rounded-lg bg-gray-100 dark:bg-slate-700 text-gray-700 dark:text-slate-200 cursor-pointer hover:bg-gray-200 dark:hover:bg-slate-600">
                  {isUploadingContract ? 'Uploading...' : 'Upload signed contract'}
                  <input type="file" accept=".pdf,.doc,.docx,.png,.jpg,.jpeg" className="hidden" disabled={isUploadingContract} onChange={handleContractUpload} />
                </label>
              </div>
            )}
            {contractError && <p role="alert" className="text-xs font-semibold text-rose-600 dark:text-rose-300">{contractError}</p>}
          </div>
        )}

        {/* Inline CV / Resume Viewer */}
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <h4 className="text-sm font-bold text-gray-700 dark:text-slate-300 flex items-center gap-2">
              <FileText className="h-4 w-4 text-brand-red" />
              <span>Resume / CV Document</span>
            </h4>
            {applicant.resume_attachment && showResumePreview && (
              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  onClick={() => setShowResumePreview(false)}
                  className="inline-flex items-center gap-1.5 text-xs font-bold text-accent hover:text-accent-hover transition-colors"
                >
                  <EyeOff className="h-3.5 w-3.5" />
                  <span>Hide Preview</span>
                </button>
                <span className="text-gray-300 dark:text-slate-600">|</span>
                <a
                  href={applicant.resume_attachment}
                  target="_blank"
                  rel="noreferrer"
                  className="text-xs text-gray-500 hover:text-brand-red dark:text-slate-400 font-semibold flex items-center gap-1 transition-colors"
                >
                  <span>Open</span>
                  <ExternalLink className="h-3 w-3" />
                </a>
                {!readOnly && (<>
                <span className="text-gray-300 dark:text-slate-600">|</span>
                <label className="inline-flex items-center gap-1 text-xs font-semibold text-gray-600 hover:text-gray-900 dark:text-slate-300 dark:hover:text-white cursor-pointer transition-colors" title="Replace resume">
                  <Upload className="h-3 w-3" />
                  <span>{isUploadingResume ? 'Replacing...' : 'Replace'}</span>
                  <input
                    ref={resumeFileInputRef}
                    type="file"
                    accept=".pdf,.doc,.docx"
                    className="hidden"
                    disabled={isUploadingResume}
                    onChange={handleResumeUpload}
                  />
                </label>
                <span className="text-gray-300 dark:text-slate-600">|</span>
                <button
                  type="button"
                  disabled={isRemovingResume}
                  onClick={handleRemoveResume}
                  className="inline-flex items-center gap-1 text-xs font-semibold text-red-600 hover:text-red-700 dark:text-red-400 dark:hover:text-red-300 transition-colors disabled:opacity-50"
                  title="Remove resume"
                >
                  <Trash2 className="h-3 w-3" />
                  <span>{isRemovingResume ? 'Removing...' : 'Clear'}</span>
                </button>
                </>)}
              </div>
            )}
          </div>

          {applicant.resume_attachment ? (
            showResumePreview ? (
              <div className="h-[480px] w-full rounded-2xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-900 overflow-hidden shadow-inner flex flex-col animate-fade-in">
                <iframe
                  src={applicant.resume_attachment}
                  title="Candidate Resume"
                  className="w-full h-full border-0 bg-white dark:bg-slate-800"
                />
              </div>
            ) : (
              <div className="p-4 rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50/70 dark:bg-slate-900/50 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="flex items-center gap-3 min-w-0">
                  <div className="p-2.5 rounded-xl bg-red-50 dark:bg-red-500/10 text-brand-red border border-red-100 dark:border-red-500/20 shrink-0">
                    <FileText className="h-5 w-5" />
                  </div>
                  <div className="min-w-0">
                    <span className="text-sm font-bold text-gray-900 dark:text-slate-50 block truncate">
                      {applicant.resume_attachment.split('/').pop() || 'Candidate Resume'}
                    </span>
                    <span className="text-xs text-gray-500 dark:text-slate-400 block">PDF / Document attached</span>
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <Button
                    size="sm"
                    variant="primary"
                    icon={Eye}
                    onClick={() => setShowResumePreview(true)}
                  >
                    Preview
                  </Button>
                  <a
                    href={applicant.resume_attachment}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 text-xs font-semibold px-2.5 py-1.5 rounded-xl border border-gray-200 dark:border-slate-700 hover:bg-gray-100 dark:hover:bg-slate-800 text-gray-700 dark:text-slate-200 transition-colors"
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                    <span>Open</span>
                  </a>
                  {!readOnly && (<>
                  <label className="inline-flex items-center gap-1.5 text-xs font-semibold px-2.5 py-1.5 rounded-xl border border-gray-200 dark:border-slate-700 hover:bg-gray-100 dark:hover:bg-slate-800 text-gray-700 dark:text-slate-200 cursor-pointer transition-colors">
                    <Upload className="h-3.5 w-3.5" />
                    <span>{isUploadingResume ? 'Replacing...' : 'Replace'}</span>
                    <input
                      type="file"
                      accept=".pdf,.doc,.docx"
                      className="hidden"
                      disabled={isUploadingResume}
                      onChange={handleResumeUpload}
                    />
                  </label>
                  <button
                    type="button"
                    disabled={isRemovingResume}
                    onClick={handleRemoveResume}
                    className="inline-flex items-center gap-1.5 text-xs font-semibold px-2.5 py-1.5 rounded-xl border border-red-200 dark:border-red-900/40 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/20 transition-colors disabled:opacity-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    <span>{isRemovingResume ? 'Removing...' : 'Clear'}</span>
                  </button>
                  </>)}
                </div>
              </div>
            )
          ) : (
            <div className="py-12 text-center border border-dashed border-gray-200 dark:border-slate-700 rounded-2xl bg-gray-50 dark:bg-slate-900/40">
              <FileText className="h-8 w-8 text-gray-400 dark:text-slate-500 mx-auto mb-2" />
              <p className="text-sm font-semibold text-gray-500 dark:text-slate-400">No resume attached to this application</p>
              {!readOnly && (<>
              <label className="mt-4 inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-bold bg-accent hover:bg-accent-hover text-white cursor-pointer transition-colors">
                <FileText className="h-4 w-4" />
                <span>{isUploadingResume ? 'Uploading...' : 'Upload Resume'}</span>
                <input type="file" accept=".pdf,.doc,.docx" className="hidden" disabled={isUploadingResume} onChange={handleResumeUpload} />
              </label>
              <p className="text-xs text-gray-400 mt-2">PDF, DOC, DOCX up to 5MB</p>
              </>)}
              {resumeError && <p className="mt-2 text-sm text-red-600 font-medium">{resumeError}</p>}
            </div>
          )}
          {applicant.resume_attachment && resumeError && (
            <p className="mt-1 text-xs text-red-600 font-medium">{resumeError}</p>
          )}
        </div>

        {/* 1-Click Action Footer Bar */}
        {!readOnly && (
        <div className="fixed bottom-0 left-0 right-0 z-10 bg-white dark:bg-slate-800/95 px-6 py-4 border-t border-gray-200 dark:border-slate-700 flex flex-wrap items-center justify-between gap-3 shadow-[0_-4px_10px_rgba(0,0,0,0.03)]">
          {/* If Fresh Applied */}
          {applicant.stage === 'Open' && (
            <div className="flex items-center gap-3 w-full sm:w-auto">
              <Button
                variant="primary"
                icon={Send}
                isLoading={isActionLoading}
                onClick={() => onShortlist(applicant)}
              >
                Move to Shortlisted
              </Button>
              <Button
                variant="danger"
                isLoading={isActionLoading}
                onClick={() => handleTriggerDecision('Reject')}
              >
                Reject
              </Button>
            </div>
          )}

          {/* If Interview Completed or Ready for Decision */}
          {applicant.stage === 'Replied' && (
            <div className="flex flex-wrap items-center gap-2.5 w-full justify-end">
              <Button
                variant="primary"
                icon={UserCheck}
                isLoading={isActionLoading}
                onClick={() => handleTriggerDecision('Select')}
              >
                Move to Selected
              </Button>
              <Button
                variant="secondary"
                isLoading={isActionLoading}
                onClick={() => handleTriggerDecision('Bench')}
              >
                Talent Pool / Bench
              </Button>
              <Button
                variant="danger"
                isLoading={isActionLoading}
                onClick={() => handleTriggerDecision('Reject')}
              >
                Reject
              </Button>
            </div>
          )}

          {/* If Candidate is Selected/Accepted. Send Offer Letter opens a
              small dialog where HR uploads the actual offer letter file
              from their machine — nothing is auto-generated or sent without
              a file being picked first. The email is threaded via Job
              Offer's reference_doctype/reference_name so the candidate's
              Gmail reply syncs back into ERPNext automatically through the
              already-configured "ST HR" Email Account (incoming + outgoing
              both enabled — no new credentials needed). Onboard as Employee
              stays a separate, deliberate step HR takes once the candidate
              has actually confirmed acceptance. */}
          {(applicant.stage === 'Accepted' || applicant.pipeline_stage === 'offer_accepted') && (
            <div className="flex flex-wrap items-center justify-end gap-2.5 w-full">
              {!applicant.employee && (
                <>
                  <Button
                    variant="danger"
                    isLoading={isActionLoading}
                    onClick={() => handleTriggerDecision('Reject')}
                  >
                    Reject
                  </Button>

                  <Button
                    variant="secondary"
                    isLoading={isActionLoading}
                    onClick={() => handleTriggerDecision('Bench')}
                  >
                    Talent Pool / Bench
                  </Button>

                  {applicant.pipeline_stage !== 'offer_accepted' && (
                    <Button
                      variant="secondary"
                      icon={Send}
                      onClick={() => setIsOfferLetterOpen(true)}
                    >
                      Send Offer Letter
                    </Button>
                  )}
                </>
              )}

              {applicant.employee ? (
                <span className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-sm font-semibold text-emerald-700">
                  <UserCheck className="h-4 w-4" />
                  Onboarded as {applicant.employee}
                </span>
              ) : applicant.pipeline_stage === 'offer_accepted' ? (
                <Button
                  variant="primary"
                  icon={UserCheck}
                  isLoading={isActionLoading}
                  disabled={isActionLoading}
                  onClick={() => setIsOnboardOpen(true)}
                >
                  Onboard as Employee
                </Button>
              ) : applicant.offer && !['Draft', 'Accepted', 'Rejected'].includes(applicant.offer.status) && applicant.pipeline_stage !== 'offer_accepted' ? (
                <Button
                  variant="primary"
                  icon={CheckCircle}
                  disabled={isActionLoading}
                  onClick={() => setIsAcceptOpen(true)}
                >
                  Mark Offer Accepted
                </Button>
              ) : null}
            </div>
          )}

          {/* If Candidate is on the Bench / Talent Pool — previously a dead
              end with no way forward. Reconsider sends them back into the
              active pipeline (Replied stage) for a fresh decision; Reject
              lets HR formally close out a bench candidate who's no longer
              relevant instead of leaving them on the bench indefinitely. */}
          {applicant.stage === 'Hold' && (
            <div className="flex flex-wrap items-center gap-2.5 w-full justify-end">
              <Button
                variant="primary"
                icon={RefreshCcw}
                isLoading={isActionLoading}
                onClick={() => handleTriggerDecision('Reconsider')}
              >
                Reconsider
              </Button>
              <Button
                variant="danger"
                isLoading={isActionLoading}
                onClick={() => handleTriggerDecision('Reject')}
              >
                Reject
              </Button>
            </div>
          )}
        </div>
        )}
      </div>

      {/* Decision Confirmation Modal */}
      {isDecisionOpen && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center p-4 bg-gray-900/40 animate-fade-in">
          <div className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-2xl p-6 max-w-xl w-full max-h-[90vh] overflow-y-auto shadow-xl space-y-4">
            <h3 className="text-lg font-bold text-gray-900 dark:text-slate-50">
              Confirm Hiring Decision: {selectedDecision}
            </h3>
            <p className="text-sm text-gray-500 dark:text-slate-400">
              {selectedDecision === 'Select' && 'This will mark candidate as Selected and move them to the Selected stage.'}
              {selectedDecision === 'Bench' && 'This will move candidate to Talent Pool / Bench and send them a polite "keeping you in mind" email.'}
              {selectedDecision === 'Reconsider' && 'Take this candidate off the bench. Choose where they go.'}
              {selectedDecision === 'Reject' && 'This will mark candidate as Rejected. Review or edit the email below before it is sent.'}
            </p>
            {selectedDecision === 'Select' && (
              scheduledInterviews.length === 0 ? (
                <p className="mt-3 text-sm font-semibold text-amber-600 dark:text-amber-400 flex items-start gap-1.5">
                  <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
                  No interview has been scheduled for this candidate yet.
                </p>
              ) : !scheduledInterviews.some((iv) => iv.feedbacks && iv.feedbacks.length > 0) ? (
                <p className="mt-3 text-sm font-semibold text-amber-600 dark:text-amber-400 flex items-start gap-1.5">
                  <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
                  No interview feedback has been submitted yet.
                </p>
              ) : null
            )}

            {selectedDecision === 'Reconsider' && (
              <div className="space-y-3 border border-gray-200 dark:border-slate-700 rounded-xl p-3 bg-gray-50 dark:bg-slate-900/50">
                <div>
                  <label htmlFor="reconsider-mode" className="block text-sm font-bold text-gray-700 dark:text-slate-200 mb-1">Reconsider</label>
                  <select
                    id="reconsider-mode"
                    value={reconsiderMode}
                    onChange={(e) => setReconsiderMode(e.target.value)}
                    className="w-full bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 rounded-xl px-3 py-2 text-sm text-gray-900 dark:text-slate-50 focus:outline-none focus:border-accent"
                  >
                    <option value="same">Back to {applicant.benched_from_stage || 'Shortlisted'} (where they were benched from)</option>
                    <option value="new">For a new role (a copy starts in Applied)</option>
                  </select>
                  <p className="text-caption text-gray-500 dark:text-slate-400 mt-1">
                    {reconsiderMode === 'same'
                      ? 'Their interviews, feedback and notes stay as they were.'
                      : 'This application stays on the bench with its interviews and notes. A new application is created in Applied.'}
                  </p>
                </div>
                {reconsiderMode === 'new' && (
                  <div>
                    <label htmlFor="reconsider-opening" className="block text-sm font-bold text-gray-700 dark:text-slate-200 mb-1">Job opening for the new application *</label>
                    <select
                      id="reconsider-opening"
                      value={reconsiderOpening}
                      onChange={(e) => setReconsiderOpening(e.target.value)}
                      className="w-full bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 rounded-xl px-3 py-2 text-sm text-gray-900 dark:text-slate-50 focus:outline-none focus:border-accent"
                    >
                      <option value="">Select a job opening...</option>
                      {jobOpenings.filter((j) => j.status !== 'Closed').map((j) => (
                        <option key={j.name} value={j.name}>{j.job_title || j.name}</option>
                      ))}
                    </select>
                  </div>
                )}
              </div>
            )}

            <div>
              <label className="block text-sm font-bold text-gray-700 dark:text-slate-200 mb-1">Optional Notes / Reason</label>
              <textarea
                value={decisionNotes}
                onChange={(e) => setDecisionNotes(e.target.value)}
                placeholder="Add any internal decision notes..."
                rows={3}
                className="w-full bg-gray-50 dark:bg-slate-900 border border-gray-200 dark:border-slate-700 rounded-xl p-3 text-sm text-gray-900 dark:text-slate-50 focus:outline-none focus:border-accent focus:ring-1 focus:ring-brand-red"
              />
            </div>

            {selectedDecision === 'Reject' && (
              <div className="space-y-3 border border-gray-200 dark:border-slate-700 rounded-xl p-3 bg-gray-50 dark:bg-slate-900/50">
                <label className="flex items-center gap-2 text-sm font-bold text-gray-700 dark:text-slate-200">
                  <input type="checkbox" checked={sendRejectEmail} onChange={(e) => setSendRejectEmail(e.target.checked)} />
                  Send rejection email{rejectEmail.to ? ` to ${rejectEmail.to}` : ''}
                </label>
                {sendRejectEmail && (isLoadingRejectEmail ? (
                  <p className="text-sm text-gray-500">Loading email...</p>
                ) : (
                  <>
                    <div>
                      <label className="block text-label font-bold text-gray-700 dark:text-slate-200 mb-1">Subject</label>
                      <input
                        type="text"
                        value={rejectEmail.subject}
                        onChange={(e) => setRejectEmail({ ...rejectEmail, subject: e.target.value })}
                        className="w-full bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 rounded-xl px-3 py-2 text-sm text-gray-900 dark:text-slate-50 focus:outline-none focus:border-accent"
                      />
                    </div>
                    <div>
                      <label className="block text-label font-bold text-gray-700 dark:text-slate-200 mb-1">Message</label>
                      <textarea
                        rows={8}
                        value={rejectEmail.body}
                        onChange={(e) => setRejectEmail({ ...rejectEmail, body: e.target.value })}
                        className="w-full bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 rounded-xl p-3 text-sm text-gray-900 dark:text-slate-50 focus:outline-none focus:border-accent"
                      />
                    </div>
                  </>
                ))}
              </div>
            )}

            <div className="flex items-center justify-end gap-3 pt-2">
              <Button variant="ghost" onClick={() => { setIsDecisionOpen(false); setDecisionNotes(''); }}>
                Cancel
              </Button>
              <Button
                variant={
                  selectedDecision === 'Select'
                    ? 'success'
                    : selectedDecision === 'Bench'
                      ? 'warning'
                      : selectedDecision === 'Reconsider'
                        ? 'primary'
                        : 'danger'
                }
                isLoading={isActionLoading}
                onClick={confirmDecision}
              >
                Confirm {selectedDecision}
              </Button>
            </div>
          </div>
        </div>
      )}

      <AcceptOfferDialog
        isOpen={isAcceptOpen}
        onClose={() => setIsAcceptOpen(false)}
        candidateName={applicant.applicant_name}
        onConfirm={handleAcceptOffer}
      />

      <OnboardDialog
        isOpen={isOnboardOpen}
        onClose={() => setIsOnboardOpen(false)}
        applicantId={applicant.name}
        candidateName={applicant.applicant_name}
        onConfirm={handleOnboard}
      />

      {/* Send Offer Letter — requires an actual file upload, nothing is
          auto-generated. The uploaded file is attached to the email
          exactly as HR provided it. */}
      {isOfferLetterOpen && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center p-4 bg-gray-900/40 animate-fade-in">
          <div className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-2xl p-6 max-w-xl w-full max-h-[90vh] overflow-y-auto shadow-xl space-y-4">
            <h3 className="text-lg font-bold text-gray-900 dark:text-slate-50">Send Offer Letter</h3>
            <p className="text-sm text-gray-500 dark:text-slate-400">
              Upload the offer letter file and review the email before sending to <span className="font-semibold text-gray-900 dark:text-slate-100">{applicant.applicant_name}</span>.
            </p>

            <div>
              <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
                <label className="block text-sm font-bold text-gray-700 dark:text-slate-200">
                  Offer Letter Attachment *
                </label>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={async () => {
                      if (!applicant?.name) return;
                      try {
                        const res = await callApi('st_automation.api.recruitment.get_applicant_details', { applicant_id: applicant.name }, 'GET');
                        const file = res.data?.offer_letter_file || null;
                        setOfferFileOnRecord(file);
                        setUseExistingAttachment(Boolean(file));
                        if (file) {
                          setOfferLetterFile(null);
                          if (offerFileInputRef.current) offerFileInputRef.current.value = '';
                          addToast(`Fetched offer letter: ${file.file_name}`, 'success');
                        } else {
                          addToast('No created offer letter found for this candidate.', 'error');
                        }
                      } catch {
                        addToast('Failed to fetch created offer letter.', 'error');
                      }
                    }}
                    className="inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-1 rounded-lg border border-gray-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-gray-100 dark:hover:bg-slate-700 text-gray-700 dark:text-slate-200 transition-colors cursor-pointer"
                  >
                    <RefreshCcw className="h-3 w-3" />
                    Fetch from Created Offer Letter
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      window.open('/hr-ops#/offer-letters', '_blank', 'noopener,noreferrer');
                    }}
                    className="inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-1 rounded-lg border border-accent/30 bg-accent/10 hover:bg-accent/20 text-accent transition-colors cursor-pointer"
                  >
                    <ExternalLink className="h-3 w-3" />
                    Create Offer Letter
                  </button>
                </div>
              </div>

              {offerFileOnRecord && useExistingAttachment ? (
                <div className="p-3.5 rounded-xl border border-emerald-200 dark:border-emerald-800/40 bg-emerald-50/70 dark:bg-emerald-950/20 space-y-2.5">
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <div className="p-2 rounded-lg bg-white dark:bg-slate-800 text-emerald-600 dark:text-emerald-400 border border-emerald-100 dark:border-emerald-800/40 shrink-0">
                        <FileText className="h-4 w-4" />
                      </div>
                      <div className="min-w-0">
                        <span className="text-[11px] font-bold uppercase tracking-wider text-emerald-700 dark:text-emerald-300 block">
                          Offer Letter on File
                        </span>
                        <span className="text-sm font-semibold text-gray-900 dark:text-slate-100 truncate block">
                          {offerFileOnRecord.file_name}
                        </span>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setUseExistingAttachment(false)}
                      className="text-xs font-semibold px-2.5 py-1.5 rounded-lg border border-gray-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-gray-100 dark:hover:bg-slate-700 text-gray-700 dark:text-slate-200 shrink-0 transition-colors cursor-pointer"
                    >
                      Upload different file
                    </button>
                  </div>
                  <p className="text-[11px] text-emerald-600 dark:text-emerald-400 font-medium">
                    ✓ This offer letter will be emailed to {applicant.applicant_name}. Upload a different file to replace it.
                  </p>
                </div>
              ) : (
                <div className="space-y-2">
                  <div className="flex items-center gap-2">
                    <input
                      ref={offerFileInputRef}
                      type="file"
                      accept=".pdf,.doc,.docx"
                      onChange={(e) => setOfferLetterFile(e.target.files?.[0] || null)}
                      className="w-full text-sm text-gray-700 dark:text-slate-200 file:mr-3 file:py-2 file:px-3 file:rounded-lg file:border-0 file:text-sm file:font-bold file:bg-gray-100 dark:file:bg-slate-700 file:text-gray-700 dark:file:text-slate-200 hover:file:bg-gray-200 cursor-pointer"
                    />
                    {offerLetterFile && (
                      <button
                        type="button"
                        onClick={() => {
                          setOfferLetterFile(null);
                          if (offerFileInputRef.current) offerFileInputRef.current.value = '';
                        }}
                        className="shrink-0 inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-2 rounded-lg bg-gray-100 hover:bg-red-50 text-gray-600 hover:text-red-600 dark:bg-slate-700 dark:hover:bg-red-950/40 dark:text-slate-300 dark:hover:text-red-400 transition-colors border border-gray-200 dark:border-slate-600 cursor-pointer"
                        title="Clear selected file"
                      >
                        <X className="h-3.5 w-3.5" />
                        <span>Clear</span>
                      </button>
                    )}
                  </div>
                  {offerLetterFile && (
                    <div className="text-xs text-gray-700 dark:text-slate-300 break-all bg-gray-50 dark:bg-slate-900 p-2.5 rounded-xl border border-gray-200 dark:border-slate-700 flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <FileText className="h-4 w-4 text-brand-red shrink-0" />
                        <div className="min-w-0">
                          <span className="font-semibold block text-gray-500 dark:text-slate-400">Selected File:</span>
                          <span className="truncate block font-medium text-gray-900 dark:text-slate-100">{offerLetterFile.name}</span>
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => {
                          setOfferLetterFile(null);
                          if (offerFileInputRef.current) offerFileInputRef.current.value = '';
                        }}
                        className="text-gray-400 hover:text-red-600 shrink-0 p-1 rounded-lg hover:bg-gray-200 dark:hover:bg-slate-800 transition-colors cursor-pointer"
                        title="Remove file"
                      >
                        <X className="h-4 w-4" />
                      </button>
                    </div>
                  )}
                  {!offerFileOnRecord && (
                    <p className="text-xs text-gray-500 dark:text-slate-400">No offer letter on file yet. Upload the offer letter (PDF or Word) to send.</p>
                  )}
                  {offerFileOnRecord && (
                    <div className="pt-1">
                      <button
                        type="button"
                        onClick={() => {
                          setUseExistingAttachment(true);
                          setOfferLetterFile(null);
                          if (offerFileInputRef.current) offerFileInputRef.current.value = '';
                        }}
                        className="text-xs font-semibold text-accent hover:underline flex items-center gap-1 cursor-pointer"
                      >
                        ← Use the offer letter on file ({offerFileOnRecord.file_name})
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Email Preview & Customization */}
            <div className="space-y-3 border border-gray-200 dark:border-slate-700 rounded-xl p-4 bg-gray-50 dark:bg-slate-900/50">
              <span className="text-xs font-bold uppercase tracking-wider text-gray-500 dark:text-slate-400 block">
                Email Preview &amp; Customization
              </span>
              <div>
                <label className="block text-label font-bold text-gray-700 dark:text-slate-200 mb-1">To</label>
                <input
                  type="text"
                  disabled
                  value={applicant.email_id || 'No email on file'}
                  className="w-full bg-gray-100 dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl px-3 py-2 text-sm text-gray-600 dark:text-slate-400 cursor-not-allowed"
                />
              </div>
              <div>
                <label className="block text-label font-bold text-gray-700 dark:text-slate-200 mb-1">Subject</label>
                <input
                  type="text"
                  value={offerEmail.subject}
                  onChange={(e) => setOfferEmail({ ...offerEmail, subject: e.target.value })}
                  className="w-full bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl px-3 py-2 text-sm text-gray-900 dark:text-slate-50 focus:outline-none focus:border-accent"
                />
              </div>
              <div>
                <label className="block text-label font-bold text-gray-700 dark:text-slate-200 mb-1">Message</label>
                <textarea
                  rows={8}
                  value={offerEmail.body}
                  onChange={(e) => setOfferEmail({ ...offerEmail, body: e.target.value })}
                  className="w-full bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl p-3 text-sm text-gray-900 dark:text-slate-50 focus:outline-none focus:border-accent"
                />
              </div>
            </div>

            <div className="flex items-center justify-end gap-3 pt-2">
              <Button
                variant="ghost"
                onClick={() => {
                  setIsOfferLetterOpen(false);
                  setOfferLetterFile(null);
                  if (offerFileInputRef.current) offerFileInputRef.current.value = '';
                }}
              >
                Cancel
              </Button>
              <Button
                variant="primary"
                icon={Send}
                isLoading={isSendingOffer}
                disabled={(!offerLetterFile && !(useExistingAttachment && offerFileOnRecord)) || !offerEmail.subject.trim() || !offerEmail.body.trim()}
                onClick={handleSendOfferLetter}
              >
                Send Offer Letter
              </Button>
            </div>
          </div>
        </div>
      )}
    </SlideOver>
  );
}
