import { DialogA11y } from '../../components/common/DialogA11y';
import React, { useState, useEffect } from 'react';
import { exitApi } from '../../api/exitApi';
import { useToast } from '../../components/common/Toast';
import { Plus, ChevronDown, ChevronUp, CheckCircle2, Clock, Lock, UserMinus, Send, Copy, LinkIcon, Link2Off, MessageSquarePlus, User, AlertTriangle, LogOut, Calendar, FileText, Mail, Eye, X, Download } from 'lucide-react';
import ExitDocumentModal from './ExitDocumentModal';
import { DateInput } from '../../components/common/DateInput';

export function ExitPipelineView({ pipelineData, isLoading, onRefresh, onStartSeparation }) {
  const { addToast } = useToast();
  const [isActionLoading, setIsActionLoading] = useState(false);
  const [expandedRow, setExpandedRow] = useState(null);
  const [showCompleted, setShowCompleted] = useState(false);
  const [commentInputs, setCommentInputs] = useState({});
  const [assignInputs, setAssignInputs] = useState({});
  const [markLeftDialog, setMarkLeftDialog] = useState(null); // { employee, employee_name }
  const [relievingDate, setRelievingDate] = useState(new Date().toISOString().split('T')[0]);
  const [documentModalState, setDocumentModalState] = useState(null); // { isOpen, separation, taskName }
  const [emailsBySep, setEmailsBySep] = useState({});
  const [emailPreview, setEmailPreview] = useState(null);

  useEffect(() => {
    if (!expandedRow) return;
    let cancelled = false;
    exitApi.getExitEmails(expandedRow)
      .then((res) => {
        if (!cancelled) {
          const list = Array.isArray(res) ? res : (Array.isArray(res?.data) ? res.data : Array.isArray(res?.emails) ? res.emails : Array.isArray(res?.message) ? res.message : []);
          setEmailsBySep((prev) => ({ ...prev, [expandedRow]: list }));
        }
      })
      .catch(() => {
        if (!cancelled) {
          setEmailsBySep((prev) => ({ ...prev, [expandedRow]: [] }));
        }
      });
    return () => { cancelled = true; };
  }, [expandedRow]);

  const handleCompleteStage = async (separation, taskName) => {
    setIsActionLoading(true);
    try {
      await exitApi.completeStage(separation, taskName);
      addToast('Task completed!', 'success');
      onRefresh();
    } catch (err) {
      addToast(err.message || 'Failed to complete task', 'error');
    } finally {
      setIsActionLoading(false);
    }
  };

  const handleResendLink = async (separation) => {
    setIsActionLoading(true);
    try {
      const res = await exitApi.resendStatusLink(separation);
      addToast(res.message || 'Link generated!', 'success');
      onRefresh();
    } catch (err) {
      addToast(err.message || 'Failed to resend link', 'error');
    } finally {
      setIsActionLoading(false);
    }
  };

  const handleRevokeLink = async (separation) => {
    setIsActionLoading(true);
    try {
      await exitApi.revokeStatusLink(separation);
      addToast('Link revoked!', 'success');
      onRefresh();
    } catch (err) {
      addToast(err.message || 'Failed to revoke link', 'error');
    } finally {
      setIsActionLoading(false);
    }
  };

  const handleAssignTask = async (taskName) => {
    const user = assignInputs[taskName];
    if (!user) return;
    setIsActionLoading(true);
    try {
      await exitApi.assignTask(taskName, user);
      addToast('Task assigned!', 'success');
      setAssignInputs(prev => ({ ...prev, [taskName]: '' }));
      onRefresh();
    } catch (err) {
      addToast(err.message || 'Failed to assign task', 'error');
    } finally {
      setIsActionLoading(false);
    }
  };

  const handleAddComment = async (taskName) => {
    const comment = commentInputs[taskName];
    if (!comment?.trim()) return;
    setIsActionLoading(true);
    try {
      await exitApi.addTaskComment(taskName, comment);
      addToast('Note added!', 'success');
      setCommentInputs(prev => ({ ...prev, [taskName]: '' }));
    } catch (err) {
      addToast(err.message || 'Failed to add note', 'error');
    } finally {
      setIsActionLoading(false);
    }
  };

  const handleMarkLeft = async () => {
    if (!markLeftDialog) return;
    setIsActionLoading(true);
    try {
      const res = await exitApi.markEmployeeLeft(markLeftDialog.employee, relievingDate);
      addToast(res.message || 'Employee marked as Left!', 'success');
      setMarkLeftDialog(null);
      onRefresh();
    } catch (err) {
      addToast(err.message || 'Failed to mark as left', 'error');
    } finally {
      setIsActionLoading(false);
    }
  };

  const copyToClipboard = (text) => {
    navigator.clipboard.writeText(text).then(() => addToast('Link copied!', 'success'));
  };

  if (isLoading && !pipelineData) {
    return (
      <div className="space-y-4">
        {[1,2,3].map(i => (
          <div key={i} className="bg-white dark:bg-slate-800 rounded-xl h-20 animate-pulse border border-slate-200 dark:border-slate-700" />
        ))}
      </div>
    );
  }

  const allSeparations = pipelineData?.separations || [];
  const separations = allSeparations.filter(sep => showCompleted ? sep.boarding_status === 'Completed' : sep.boarding_status !== 'Completed');

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4">
        <div>
          <h2 className="text-2xl font-bold font-poppins text-slate-900 dark:text-white">Exit Pipeline</h2>
          <p className="text-sm text-slate-500 mt-1">{separations.length} {showCompleted ? 'completed' : 'active'} separation{separations.length !== 1 ? 's' : ''}</p>
        </div>
        <div className="flex items-center gap-3">
          <div className="flex bg-slate-100 dark:bg-slate-700 rounded-xl p-1">
            <button
              onClick={() => setShowCompleted(false)}
              className={`px-4 py-1.5 text-sm font-medium rounded-lg transition-colors ${!showCompleted ? 'bg-white dark:bg-slate-600 text-slate-900 dark:text-white shadow-sm' : 'text-slate-500'}`}
            >Active</button>
            <button
              onClick={() => setShowCompleted(true)}
              className={`px-4 py-1.5 text-sm font-medium rounded-lg transition-colors ${showCompleted ? 'bg-white dark:bg-slate-600 text-slate-900 dark:text-white shadow-sm' : 'text-slate-500'}`}
            >Completed</button>
          </div>
          <button
            onClick={onStartSeparation}
            className="flex items-center gap-2 px-4 py-2.5 text-sm font-bold text-white bg-accent rounded-xl hover:bg-accent-hover transition-colors shadow-sm"
          >
            <Plus className="h-4 w-4" /> Initiate Separation
          </button>
        </div>
      </div>

      {/* Empty State */}
      {separations.length === 0 && (
        <div className="bg-white dark:bg-slate-800 rounded-2xl shadow-sm border border-slate-200 dark:border-slate-700 p-12 text-center">
          <div className="w-16 h-16 bg-slate-100 dark:bg-slate-700 rounded-2xl flex items-center justify-center mx-auto mb-4">
            <UserMinus className="h-8 w-8 text-slate-400" />
          </div>
          <h3 className="text-lg font-bold text-slate-900 dark:text-white mb-2">
            {showCompleted ? 'No Completed Separations' : 'No Active Separations'}
          </h3>
          <p className="text-slate-500 dark:text-slate-400 mb-6">
            {showCompleted ? 'Completed separations will appear here.' : 'Initiate a separation when an employee resigns or is released.'}
          </p>
          {!showCompleted && (
            <button onClick={onStartSeparation} className="px-5 py-2.5 text-sm font-bold text-white bg-accent rounded-xl hover:bg-accent-hover transition-colors">
              <Plus className="inline h-4 w-4 mr-1 -mt-0.5" /> Initiate Separation
            </button>
          )}
        </div>
      )}

      {/* Pipeline Cards */}
      <div className="space-y-4">
        {separations.map((sep) => {
          const isExpanded = expandedRow === sep.name;
          const allDone = sep.percent_complete >= 100;
          const isLeft = sep.employee_status === 'Left';

          return (
            <div key={sep.name} className="bg-white dark:bg-slate-800 rounded-2xl shadow-sm border border-slate-200 dark:border-slate-700 overflow-hidden transition-shadow hover:shadow-md">
              {/* Row Header */}
              <div
                className="flex items-center justify-between p-5 cursor-pointer"
                onClick={() => setExpandedRow(isExpanded ? null : sep.name)}
              >
                <div className="flex items-center gap-4">
                  {sep.image ? (
                    <img src={sep.image} alt="" className="w-12 h-12 rounded-xl object-cover" />
                  ) : (
                    <div className="w-12 h-12 rounded-xl bg-gray-100 dark:bg-slate-800 flex items-center justify-center text-accent font-bold text-lg">
                      {sep.employee_name?.charAt(0)}
                    </div>
                  )}
                  <div>
                    <div className="font-bold text-slate-900 dark:text-white flex items-center gap-2">
                      {sep.employee_name}
                      {isLeft && <span className="text-xs font-bold text-red-600 bg-red-50 dark:bg-red-900/20 px-2 py-0.5 rounded-full">Left</span>}
                    </div>
                    <div className="text-sm text-slate-500">{sep.employee} · {sep.designation || ''} {sep.department ? `· ${sep.department}` : ''}</div>
                  </div>
                </div>

                <div className="flex items-center gap-6">
                  {sep.resignation_letter_date && (
                    <div className="hidden sm:block text-right">
                      <div className="text-xs text-slate-400 font-medium">Resigned</div>
                      <div className="text-sm text-slate-700 dark:text-slate-300">{sep.resignation_letter_date}</div>
                    </div>
                  )}

                  <div className="flex items-center gap-3 min-w-[140px]">
                    <div className="flex-1 h-2.5 bg-slate-100 dark:bg-slate-700 rounded-full overflow-hidden">
                      <div
                        className={`h-full rounded-full transition-all duration-700 ${allDone ? 'bg-green-500' : 'bg-accent'}`}
                        style={{ width: `${Math.min(sep.percent_complete, 100)}%` }}
                      />
                    </div>
                    <span className="text-sm font-bold text-slate-700 dark:text-slate-300 min-w-[35px] text-right">{Math.round(sep.percent_complete)}%</span>
                  </div>

                  {isExpanded ? <ChevronUp className="h-5 w-5 text-slate-400" /> : <ChevronDown className="h-5 w-5 text-slate-400" />}
                </div>
              </div>

              {/* Expanded Content */}
              {isExpanded && (
                <div className="border-t border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/50 p-6 animate-fade-in">
                  {/* Mark as Left Banner */}
                  {allDone && !isLeft && (
                    <div className="mb-5 p-4 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-xl flex items-center justify-between">
                      <div className="flex items-center gap-3">
                        <AlertTriangle className="h-5 w-5 text-amber-600 flex-shrink-0" />
                        <div>
                          <div className="font-semibold text-amber-800 dark:text-amber-200">All exit tasks completed</div>
                          <div className="text-sm text-amber-600 dark:text-amber-400">Mark the employee as Left to finalize the separation.</div>
                        </div>
                      </div>
                      <button
                        onClick={() => { setMarkLeftDialog({ employee: sep.employee, employee_name: sep.employee_name }); setRelievingDate(new Date().toISOString().split('T')[0]); }}
                        className="flex items-center gap-2 px-4 py-2 text-sm font-bold text-white bg-amber-600 rounded-lg hover:bg-amber-700 transition-colors flex-shrink-0"
                      >
                        <LogOut className="h-4 w-4" /> Mark as Left
                      </button>
                    </div>
                  )}

                  {/* Magic Link Section */}
                  <div className="flex flex-wrap items-center justify-between gap-3 mb-6">
                    <h4 className="font-bold text-slate-900 dark:text-white flex items-center gap-2">
                      <CheckCircle2 className="h-5 w-5 text-accent" /> Exit Checklist
                    </h4>
                    <div className="flex items-center gap-2">
                      {sep.token && (
                        <button onClick={() => copyToClipboard(sep.status_url)} className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-600 dark:text-slate-300 bg-white dark:bg-slate-700 border border-slate-200 dark:border-slate-600 rounded-lg hover:bg-slate-50 dark:hover:bg-slate-600 transition-colors">
                          <Copy className="h-3.5 w-3.5" /> Copy Link
                        </button>
                      )}
                      {sep.token && (
                        <button onClick={() => handleRevokeLink(sep.name)} disabled={isActionLoading} className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-600 dark:text-slate-300 bg-white dark:bg-slate-700 border border-slate-200 dark:border-slate-600 rounded-lg hover:bg-slate-50 dark:hover:bg-slate-600 transition-colors disabled:opacity-50">
                          <Link2Off className="h-3.5 w-3.5" /> Revoke
                        </button>
                      )}
                      <button onClick={() => handleResendLink(sep.name)} disabled={isActionLoading} className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-bold text-white bg-accent rounded-lg hover:bg-accent-hover transition-colors disabled:opacity-50">
                        <Send className="h-3.5 w-3.5" /> {sep.token ? 'Resend' : 'Generate'} Link
                      </button>
                    </div>
                  </div>

                  {sep.token && sep.status_url && (
                    <div className="mb-5 p-3 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-lg text-xs flex items-center gap-2">
                      <LinkIcon className="h-3.5 w-3.5 text-slate-400 flex-shrink-0" />
                      <a href={sep.status_url} target="_blank" rel="noreferrer" className="text-accent hover:underline truncate">{sep.status_url}</a>
                    </div>
                  )}

                  {/* Task List */}
                  <div className="space-y-3">
                    {sep.tasks?.map((task, idx) => {
                      const isCompleted = task.status === 'Completed';
                      const isCurrent = !isCompleted && (idx === 0 || sep.tasks[idx - 1].status === 'Completed');
                      const isLocked = !isCompleted && !isCurrent;

                      return (
                        <div
                          key={task.name}
                          className={`rounded-xl border transition-all ${
                            isCompleted ? 'bg-white dark:bg-slate-800 border-green-200 dark:border-green-900/40' :
                            isCurrent ? 'bg-white dark:bg-slate-800 border-gray-200 dark:border-slate-700 shadow-sm ring-1 ring-accent/20' :
                            'bg-slate-100/50 dark:bg-slate-900/30 border-slate-200 dark:border-slate-700 opacity-60'
                          }`}
                        >
                          <div className="flex items-center justify-between p-4">
                            <div className="flex items-center gap-4 flex-1 min-w-0">
                              <div className={`w-9 h-9 rounded-xl flex items-center justify-center text-sm font-bold flex-shrink-0 ${
                                isCompleted ? 'bg-green-100 text-green-600 dark:bg-green-900/30 dark:text-green-400' :
                                isCurrent ? 'bg-gray-100 dark:bg-slate-800 text-accent' :
                                'bg-slate-200 text-slate-400 dark:bg-slate-700'
                              }`}>
                                {isCompleted ? <CheckCircle2 className="h-5 w-5" /> : isLocked ? <Lock className="h-4 w-4" /> : idx + 1}
                              </div>
                              <div className="min-w-0 flex-1">
                                <div className={`font-semibold truncate ${isCompleted ? 'text-slate-600 dark:text-slate-400' : isCurrent ? 'text-slate-900 dark:text-white' : 'text-slate-400'}`}>
                                  {task.subject}
                                </div>
                                <div className="flex items-center gap-3 mt-1 text-xs text-slate-400">
                                  {task.assigned_to?.length > 0 && (
                                    <span className="flex items-center gap-1"><User className="h-3 w-3" /> {task.assigned_to[0].split('@')[0]}{task.assigned_to.length > 1 ? ` +${task.assigned_to.length - 1}` : ''}</span>
                                  )}
                                  {task.completed_by && <span>Done by {task.completed_by.split('@')[0]}</span>}
                                  {task.completed_on && <span>on {task.completed_on}</span>}
                                </div>
                              </div>
                            </div>

                            <div className="flex items-center gap-2 flex-shrink-0 ml-3">
                              {isCurrent && (
                                <>
                                  <input
                                    type="email"
                                    placeholder="Assign to email..."
                                    value={assignInputs[task.name] || ''}
                                    onChange={e => setAssignInputs(prev => ({ ...prev, [task.name]: e.target.value }))}
                                    onClick={e => e.stopPropagation()}
                                    className="hidden lg:block w-40 px-2.5 py-1.5 text-xs border border-slate-300 dark:border-slate-600 rounded-lg bg-white dark:bg-slate-700 text-slate-900 dark:text-white outline-none focus:ring-1 focus:ring-orange-500"
                                  />
                                  {assignInputs[task.name] && (
                                    <button onClick={() => handleAssignTask(task.name)} disabled={isActionLoading} className="px-2.5 py-1.5 text-xs font-medium text-accent border border-gray-200 dark:border-slate-700 rounded-lg hover:bg-accent hover:text-white transition-colors disabled:opacity-50">
                                      Assign
                                    </button>
                                  )}
                                  {task.subject.startsWith('Exit Documents') ? (
                                    <button
                                      onClick={() => setDocumentModalState({ isOpen: true, separation: sep.name, taskName: task.name })}
                                      disabled={isActionLoading}
                                      className="flex items-center gap-2 px-4 py-2 text-sm font-bold text-white bg-blue-600 rounded-lg hover:bg-blue-700 transition-colors shadow-sm disabled:opacity-50"
                                    >
                                      <FileText className="w-4 h-4" />
                                      Generate Documents
                                    </button>
                                  ) : (
                                    <button
                                      onClick={() => handleCompleteStage(sep.name, task.name)}
                                      disabled={isActionLoading}
                                      className="px-4 py-2 text-sm font-bold text-white bg-accent rounded-lg hover:bg-accent-hover transition-colors shadow-sm disabled:opacity-50"
                                    >
                                      Mark Complete
                                    </button>
                                  )}
                                </>
                              )}
                              {isCompleted && (
                                <span className="text-xs font-bold text-green-600 dark:text-green-400 bg-green-50 dark:bg-green-900/20 px-3 py-1.5 rounded-lg">Completed</span>
                              )}
                              {isLocked && (
                                <span className="text-xs font-medium text-slate-400 bg-slate-100 dark:bg-slate-700 px-3 py-1.5 rounded-lg">Locked</span>
                              )}
                            </div>
                          </div>

                          {isCurrent && (
                            <div className="px-4 pb-4 flex items-center gap-2">
                              <input
                                type="text"
                                placeholder="Add a note..."
                                value={commentInputs[task.name] || ''}
                                onChange={e => setCommentInputs(prev => ({ ...prev, [task.name]: e.target.value }))}
                                onKeyDown={e => e.key === 'Enter' && handleAddComment(task.name)}
                                className="flex-1 px-3 py-2 text-xs border border-slate-200 dark:border-slate-600 rounded-lg bg-slate-50 dark:bg-slate-900 text-slate-900 dark:text-white outline-none focus:ring-1 focus:ring-orange-500"
                              />
                              {commentInputs[task.name] && (
                                <button onClick={() => handleAddComment(task.name)} disabled={isActionLoading} className="flex items-center gap-1 px-3 py-2 text-xs font-medium text-accent hover:bg-accent hover:text-white border border-gray-200 dark:border-slate-700 rounded-lg transition-colors disabled:opacity-50">
                                  <MessageSquarePlus className="h-3.5 w-3.5" /> Add
                                </button>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>

                  {/* Emails Sent Section */}
                  {(emailsBySep[sep.name] || []).length > 0 && (
                    <div className="mt-6 pt-5 border-t border-slate-200 dark:border-slate-700">
                      <h4 className="font-bold text-slate-900 dark:text-white flex items-center gap-2 mb-3">
                        <Mail className="h-4 w-4 text-accent" /> Emails Sent
                      </h4>
                      <div className="space-y-2.5">
                        {(emailsBySep[sep.name] || []).map((email, eIdx) => {
                          const recipient = email.recipients || email.recipient || '';
                          const sentDate = email.creation || email.sent_on || email.date || '';
                          const attachments = Array.isArray(email.attachments) ? email.attachments : [];
                          return (
                            <div key={email.name || eIdx} className="p-3.5 bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl flex flex-col gap-2">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div className="min-w-0 flex-1">
                                  <div className="font-semibold text-sm text-slate-900 dark:text-white truncate">{email.subject || '(No Subject)'}</div>
                                  <div className="text-xs text-slate-500 dark:text-slate-400 flex flex-wrap items-center gap-2 mt-0.5">
                                    {recipient && <span>To: {recipient}</span>}
                                    {sentDate && <span>• {String(sentDate).split(' ')[0]}</span>}
                                  </div>
                                </div>
                                <button
                                  type="button"
                                  onClick={() => setEmailPreview(email)}
                                  className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-200 bg-slate-100 dark:bg-slate-700 hover:bg-slate-200 dark:hover:bg-slate-600 rounded-lg transition-colors flex-shrink-0"
                                >
                                  <Eye className="h-3.5 w-3.5" /> Preview Email
                                </button>
                              </div>
                              {attachments.length > 0 && (
                                <div className="flex flex-wrap items-center gap-1.5 pt-1">
                                  {attachments.map((att, aIdx) => {
                                    const label = typeof att === 'string' ? att : (att.filename || att.label || att.file_name || att.name || 'Attachment');
                                    let href = att?.url;
                                    if (!href) {
                                      if (att?.type === 'relieving' || /relieving/i.test(label) || att?.type === 'Relieving') {
                                        href = `/api/method/st_automation.api.exit.download_exit_document_pdf?separation=${encodeURIComponent(sep.name)}&letter_type=Relieving`;
                                      } else if (att?.type === 'experience' || /experience/i.test(label) || att?.type === 'Experience') {
                                        href = `/api/method/st_automation.api.exit.download_exit_document_pdf?separation=${encodeURIComponent(sep.name)}&letter_type=Experience`;
                                      } else if (att?.type === 'salary_slip' && att?.docname) {
                                        href = `/api/method/frappe.utils.print_format.download_pdf?doctype=Salary%20Slip&name=${encodeURIComponent(att.docname)}&format=Standard`;
                                      } else if (att?.doctype === 'Salary Slip' || att?.type === 'Salary Slip' || att?.salary_slip || /salary/i.test(label)) {
                                        const slipName = att?.docname || att?.name || att?.salary_slip || label;
                                        href = `/api/method/frappe.utils.print_format.download_pdf?doctype=Salary%20Slip&name=${encodeURIComponent(slipName)}&format=Standard`;
                                      }
                                    }
                                    return href ? (
                                      <a
                                        key={aIdx}
                                        href={href}
                                        target="_blank"
                                        rel="noreferrer"
                                        className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium text-accent bg-accent/10 hover:bg-accent/20 rounded-full transition-colors"
                                      >
                                        <Download className="h-3 w-3" /> {label}
                                      </a>
                                    ) : (
                                      <span key={aIdx} className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium text-slate-600 dark:text-slate-300 bg-slate-100 dark:bg-slate-700 rounded-full">
                                        {label}
                                      </span>
                                    );
                                  })}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Mark as Left Confirmation Dialog */}
      {markLeftDialog && (
        <DialogA11y onClose={() => setMarkLeftDialog(null)}><div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 animate-fade-in" onClick={() => setMarkLeftDialog(null)}>
          <div role="dialog" aria-modal="true" aria-label="Mark employee as left" className="bg-white dark:bg-slate-800 rounded-2xl shadow-xl w-full max-w-md mx-4 overflow-hidden" onClick={e => e.stopPropagation()}>
            <div className="p-6 text-center">
              <div className="w-14 h-14 bg-amber-100 dark:bg-amber-900/30 rounded-2xl flex items-center justify-center mx-auto mb-4">
                <LogOut className="h-7 w-7 text-amber-600" />
              </div>
              <h3 className="text-xl font-bold text-slate-900 dark:text-white mb-2">Mark Employee as Left</h3>
              <p className="text-slate-500 mb-6">
                This will mark <strong>{markLeftDialog.employee_name}</strong> as <strong>Left</strong> and deactivate their user account.
              </p>

              <div className="text-left mb-6">
                <label className="block text-sm font-semibold text-slate-700 dark:text-slate-300 mb-2">
                  <Calendar className="inline h-4 w-4 mr-1 -mt-0.5" /> Relieving Date *
                </label>
                <DateInput
                  type="date"
                  value={relievingDate}
                  onChange={e => setRelievingDate(e.target.value)}
                  className="w-full px-4 py-3 border border-slate-300 dark:border-slate-600 rounded-xl bg-white dark:bg-slate-700 text-slate-900 dark:text-white text-sm focus:ring-2 focus:ring-amber-500 focus:border-transparent outline-none"
                />
              </div>

              <div className="flex gap-3">
                <button onClick={() => setMarkLeftDialog(null)} className="flex-1 px-4 py-2.5 text-sm font-medium text-slate-700 dark:text-slate-300 bg-white dark:bg-slate-700 border border-slate-300 dark:border-slate-600 rounded-xl hover:bg-slate-50 transition-colors">
                  Cancel
                </button>
                <button
                  onClick={handleMarkLeft}
                  disabled={isActionLoading || !relievingDate}
                  className="flex-1 px-4 py-2.5 text-sm font-bold text-white bg-amber-600 rounded-xl hover:bg-amber-700 transition-colors disabled:opacity-50"
                >
                  {isActionLoading ? 'Processing...' : 'Confirm & Mark Left'}
                </button>
              </div>
            </div>
          </div>
        </div></DialogA11y>
      )}

      {/* Document Generator Modal */}
      <ExitDocumentModal 
        isOpen={documentModalState?.isOpen}
        onClose={() => setDocumentModalState(null)}
        separation={documentModalState?.separation}
        taskName={documentModalState?.taskName}
        onComplete={() => {
          addToast('Documents successfully sent!', 'success');
          onRefresh();
        }}
      />

      {/* Email Preview Modal */}
      {emailPreview && (
        <DialogA11y onClose={() => setEmailPreview(null)}>
          <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 animate-fade-in p-4" onClick={() => setEmailPreview(null)}>
            <div role="dialog" aria-modal="true" aria-label="Email preview" className="bg-white dark:bg-slate-800 rounded-2xl shadow-xl w-full max-w-3xl max-h-[85vh] flex flex-col overflow-hidden" onClick={e => e.stopPropagation()}>
              <div className="flex items-center justify-between px-6 py-4 border-b border-slate-200 dark:border-slate-700">
                <div className="min-w-0 pr-4">
                  <h3 className="text-base font-bold text-slate-900 dark:text-white truncate">{emailPreview.subject || '(No Subject)'}</h3>
                  {(emailPreview.recipients || emailPreview.recipient) && (
                    <p className="text-xs text-slate-500 dark:text-slate-400 truncate mt-0.5">
                      To: {emailPreview.recipients || emailPreview.recipient}
                    </p>
                  )}
                </div>
                <button type="button" onClick={() => setEmailPreview(null)} className="p-1.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 rounded-lg">
                  <X className="h-5 w-5" />
                </button>
              </div>
              <div className="flex-1 bg-white overflow-hidden">
                <iframe
                  title="Email Preview"
                  sandbox=""
                  srcDoc={emailPreview.content || emailPreview.html || ''}
                  className="w-full h-[65vh] border-0"
                />
              </div>
            </div>
          </div>
        </DialogA11y>
      )}
    </div>
  );
}
