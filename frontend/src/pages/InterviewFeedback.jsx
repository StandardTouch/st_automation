import React, { useState, useEffect } from 'react';
import { CheckCircle, AlertCircle, Loader, Star, Send } from 'lucide-react';
import { callApi } from '../api/client';
import { ratingConflict, conflictExplanationError } from '../utils/feedbackRules';

/**
 * Public-facing Interview Feedback page.
 * URL: /interview-feedback?token=<token>&interview=<interview_name>
 *
 * The interviewer receives a link in their email after being assigned.
 * No login required — token validates their identity.
 */
export default function InterviewFeedback() {
  const params = new URLSearchParams(window.location.search);
  const token = params.get('token');
  const interviewName = params.get('interview');

  const [status, setStatus] = useState('idle'); // idle | loading | success | error
  const [errorMsg, setErrorMsg] = useState('');
  const [formError, setFormError] = useState(''); // fixable input problem: keep the form, do not show "Invalid Link"
  const [feedback, setFeedback] = useState('');
  const [rating, setRating] = useState(0);
  const [hoverRating, setHoverRating] = useState(0);
  const [recommendation, setRecommendation] = useState('');
  const [techRating, setTechRating] = useState(0);
  const [commRating, setCommRating] = useState(0);
  const [conflictExplanation, setConflictExplanation] = useState('');
  const explanationError = conflictExplanationError(rating, recommendation, conflictExplanation);

  useEffect(() => {
    if (!token || !interviewName) {
      setStatus('error');
      setErrorMsg('Invalid feedback link. Please check the link in your email.');
    }
  }, []);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setFormError('');
    if (!rating) { setFormError('Please choose a star rating (1-5).'); return; }
    if (!feedback.trim()) { setFormError('Please enter your feedback before submitting.'); return; }

    if (explanationError) {
      setStatus('idle');
      return;
    }
    setStatus('loading');
    try {
      await callApi('st_automation.api.recruitment.submit_interview_feedback', {
        interview_id: interviewName,
        rating,
        recommendation,
        comments: feedback,
        conflict_explanation: ratingConflict(rating, recommendation) ? conflictExplanation.trim() : undefined,
        scorecard: { tech_rating: techRating || undefined, comm_rating: commRating || undefined },
        token,
      });
      setStatus('success');
    } catch (err) {
      const m = err.message || '';
      if (m && !/link|token|expired|already|invalid/i.test(m)) {
        // e.g. a validation message: show it on the form so the interviewer can fix it
        setStatus('idle');
        setFormError(m);
        return;
      }
      setStatus('error');
      setErrorMsg(m || 'Failed to submit feedback. This link may have already been used or expired.');
    }
  };

  // ─── Render ────────────────────────────────────────────────────────────────

  if (status === 'success') {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center p-4">
        <div className="bg-white dark:bg-slate-800 rounded-3xl shadow-xl p-10 max-w-md w-full text-center">
          <div className="w-16 h-16 bg-emerald-100 rounded-full flex items-center justify-center mx-auto mb-6">
            <CheckCircle className="h-9 w-9 text-emerald-600" />
          </div>
          <h1 className="text-2xl font-bold text-gray-900 dark:text-slate-50 mb-2">Feedback Submitted!</h1>
          <p className="text-gray-500 dark:text-slate-400">Thank you. Your feedback has been recorded in the HR system and attributed to your name.</p>
        </div>
      </div>
    );
  }

  if (status === 'error') {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center p-4">
        <div className="bg-white dark:bg-slate-800 rounded-3xl shadow-xl p-10 max-w-md w-full text-center">
          <div className="w-16 h-16 bg-red-100 rounded-full flex items-center justify-center mx-auto mb-6">
            <AlertCircle className="h-9 w-9 text-red-500" />
          </div>
          <h1 className="text-2xl font-bold text-gray-900 dark:text-slate-50 mb-2">Invalid Link</h1>
          <p className="text-gray-500 dark:text-slate-400">{errorMsg}</p>
          <p className="text-sm text-gray-400 dark:text-slate-500 mt-4">If you believe this is an error, please contact the HR team directly.</p>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gray-50 flex items-center justify-center p-4">
      <div className="bg-white dark:bg-slate-800 rounded-3xl shadow-xl w-full max-w-lg overflow-hidden">
        {/* Header */}
        <div className="bg-brand-black p-8 text-white">
          <div className="flex items-center gap-3 mb-2">
            <div className="w-10 h-10 bg-white dark:bg-slate-800/20 rounded-xl flex items-center justify-center">
              <span className="text-xl">🎯</span>
            </div>
            <span className="text-sm font-semibold text-gray-300 tracking-wide">Standard Touch HR</span>
          </div>
          <h1 className="text-2xl font-bold mt-3">Interview Feedback</h1>
          <p className="text-gray-300 text-sm mt-1">Your feedback helps us make the right hiring decisions. It will be recorded against your name in the HR system.</p>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="p-8 space-y-6">
          {/* Star Rating */}
          <div>
            <label className="block text-sm font-bold text-gray-700 dark:text-slate-200 mb-3">Overall Rating</label>
            <div className="flex items-center gap-2">
              {[1, 2, 3, 4, 5].map((star) => (
                <button
                  key={star}
                  type="button"
                  onClick={() => setRating(star)}
                  onMouseEnter={() => setHoverRating(star)}
                  onMouseLeave={() => setHoverRating(0)}
                  className="transition-transform hover:scale-110"
                >
                  <Star
                    className={`h-8 w-8 transition-colors ${
                      star <= (hoverRating || rating)
                        ? 'text-amber-400 fill-amber-400'
                        : 'text-gray-300'
                    }`}
                  />
                </button>
              ))}
              {rating > 0 && (
                <span className="ml-2 text-sm font-semibold text-gray-600 dark:text-slate-300">
                  {['', 'Poor', 'Fair', 'Good', 'Very Good', 'Excellent'][rating]}
                </span>
              )}
            </div>
          </div>

          {/* Optional sub-scores, same as the in-app scorecard */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {[['Technical Competency', techRating, setTechRating, ['Exceptional', 'Above Average', 'Meets Standard', 'Below Expectation', 'Inadequate']],
              ['Communication & Team Fit', commRating, setCommRating, ['Excellent', 'Good', 'Acceptable', 'Weak', 'Poor']]].map(([label, value, setValue, names]) => (
              <div key={label}>
                <label className="block text-sm font-bold text-gray-700 dark:text-slate-200 mb-1.5">{label}</label>
                <select value={value} onChange={(e) => setValue(Number(e.target.value))} className="w-full border border-gray-200 dark:border-slate-700 rounded-xl px-3 py-2 text-sm text-gray-900 dark:text-slate-50 bg-white dark:bg-slate-800">
                  <option value={0}>Not rated</option>
                  {[5, 4, 3, 2, 1].map((n) => <option key={n} value={n}>{n} - {names[5 - n]}</option>)}
                </select>
              </div>
            ))}
          </div>

          {/* Feedback Text */}
          <div>
            <label className="block text-sm font-bold text-gray-700 dark:text-slate-200 mb-2">
              Your Feedback <span className="text-red-500">*</span>
            </label>
            <textarea
              value={feedback}
              onChange={(e) => setFeedback(e.target.value)}
              placeholder="Share your honest assessment of the candidate — communication skills, technical ability, cultural fit, red flags, or anything else relevant..."
              rows={6}
              className="w-full border border-gray-200 dark:border-slate-700 rounded-xl px-4 py-3 text-sm text-gray-900 dark:text-slate-50 resize-none focus:outline-none focus:ring-2 focus:ring-indigo-400 focus:border-transparent placeholder-gray-400"
              required
            />
          </div>

          {/* Recommendation */}
          <div>
            <label className="block text-sm font-bold text-gray-700 dark:text-slate-200 mb-2">Recommendation</label>
            {/* Same vocabulary as the in-app scorecard (BUG-25). */}
            <div className="grid grid-cols-2 gap-3">
              {[['Strong Hire', 'Strong Hire'], ['Pass', 'Pass / Recommended'], ['Hold', 'Hold / Need Another Round'], ['Fail', 'Do Not Recommend']].map(([option, optionLabel]) => (
                <button
                  key={option}
                  type="button"
                  onClick={() => setRecommendation(option)}
                  className={`px-3 py-2.5 rounded-xl text-sm font-semibold border-2 transition-all ${
                    recommendation === option
                      ? 'border-accent bg-accent-soft text-accent-hover'
                      : 'border-gray-200 dark:border-slate-700 text-gray-600 dark:text-slate-300 hover:border-gray-400'
                  }`}
                >
                  {optionLabel}
                </button>
              ))}
            </div>
          </div>

          {ratingConflict(rating, recommendation) && (
            <div role="alert" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 space-y-2">
              <p>Your star rating ({rating}/5) and recommendation point in different directions. That is allowed, but please explain why.</p>
              <label htmlFor="conflict-explanation" className="block font-semibold">Why do they differ? *</label>
              <textarea id="conflict-explanation" rows={2} value={conflictExplanation} onChange={(e) => setConflictExplanation(e.target.value)} aria-invalid={!!explanationError} className="w-full rounded-lg border border-amber-300 bg-white p-2 text-sm text-gray-900" />
              {explanationError && <p className="text-xs text-rose-700">{explanationError}</p>}
            </div>
          )}

          {formError && <p role="alert" className="text-sm text-rose-700 font-semibold">{formError}</p>}

          {/* Submit */}
          <button
            type="submit"
            disabled={status === 'loading'}
            className="w-full bg-accent hover:bg-accent-hover text-white font-bold py-4 rounded-2xl flex items-center justify-center gap-2 transition-all shadow-md hover:shadow-xl disabled:opacity-60"
          >
            {status === 'loading' ? (
              <>
                <Loader className="h-4 w-4 animate-spin" />
                Submitting...
              </>
            ) : (
              <>
                <Send className="h-4 w-4" />
                Submit Feedback
              </>
            )}
          </button>

          <p className="text-center text-sm text-gray-400 dark:text-slate-500">
            This link is unique to you and can only be used once. Your submission will be attributed to your employee profile.
          </p>
        </form>
      </div>
    </div>
  );
}
