"""Payslip emails of a completed submission: the native HRMS email with the PDF, once for each slip.

HRMS would send it while the slip is being submitted, before anybody knows that the payroll holds. So it
runs in a job of its own after the commit. Nothing here can change the payroll.
"""
import frappe
from frappe.utils import cint, now_datetime, strip_html
from frappe.utils.background_jobs import is_job_enqueued
from redis.exceptions import RedisError

from st_automation.payroll import access
from st_automation.payroll.extensions import _flag

_ROW = "Payroll Submission Document"
# The connection broke while the mail server had the message: it may have been delivered.
_UNCLEAR = ("SMTPServerDisconnected", "TimeoutError", "timed out", "ConnectionResetError")


def enabled():
	return cint(frappe.db.get_single_value("Payroll Settings", "email_salary_slip_to_employee", cache=False))


def _job(submission):
	return f"st_payslips_{submission}"


def start(submission):
	"""After a successful submission. A problem here is only logged and shown."""
	if not enabled():
		return
	try:
		frappe.enqueue("st_automation.payroll.payslips.send", queue="long", timeout=3600, job_id=_job(submission), deduplicate=True, submission=submission)
	except Exception:
		frappe.log_error(title="Payslip emails could not be queued", message=frappe.get_traceback())


def send(submission):
	"""Worker entry point. Not whitelisted. Makes the email of every slip that has none.

	The email and the note that it exists are saved in one transaction, with the row locked. So this can run
	twice, late, at the same time or be killed anywhere, and there is still one email for each slip.
	"""
	for name in [r.name for r in _rows(submission) if r.state == "waiting"]:
		frappe.db.commit()
		row = frappe.db.get_value(_ROW, name, ["document_name", "email_queue", "emailed_on", "email_error"], as_dict=True, for_update=True)
		if row.email_queue or row.emailed_on or row.email_error or _mail(row.document_name):
			continue
		try:
			with _in_this_transaction():
				frappe.get_doc("Salary Slip", row.document_name).email_salary_slip()
			mail = _mail(row.document_name)
			if not mail:
				frappe.throw("HRMS did not create an email for this salary slip.")
			frappe.db.set_value(_ROW, name, {"email_queue": mail, "emailed_on": now_datetime()}, update_modified=False)
		except Exception as e:
			frappe.db.rollback()
			frappe.db.set_value(_ROW, name, "email_error", strip_html(str(e))[:500] or type(e).__name__, update_modified=False)
			frappe.log_error(title="Payslip email failed", message=frappe.get_traceback())
	frappe.db.commit()


def _in_this_transaction():
	"""HRMS hands the finished email to another job that nobody can look up, unless this flag is set. Only HRMS
	reads the flag here: Frappe itself uses `frappe.in_test`."""
	return _flag("in_test", True)


def _mail(slip):
	return frappe.db.get_value("Email Queue", {"reference_doctype": "Salary Slip", "reference_name": slip}, order_by="creation desc")


def _rows(submission):
	"""Slips with the state of their email: waiting, queued, sent, failed, unclear or no_address."""
	rows = frappe.db.sql(
		f"""select d.name, d.document_name, d.employee, d.emailed_on, d.email_error, d.email_queue, s.employee_name, e.prefered_email as address
		from `tab{_ROW}` d join `tabSalary Slip` s on s.name = d.document_name join `tabEmployee` e on e.name = d.employee
		where d.parent = %s and d.document_type = 'Salary Slip' and s.docstatus = 1 order by d.idx""", submission, as_dict=True)
	for r in rows:
		r.mail = frappe.db.get_value("Email Queue", r.email_queue or _mail(r.document_name), ["name", "status", "error"], as_dict=True)
		if r.mail and r.mail.status == "Error" and any(x in (r.mail.error or "") for x in _UNCLEAR):
			r.state, r.email_error = "unclear", "The connection to the mail server broke while sending. The employee may have received it. Ask before sending it again from the Email Queue."
		elif r.mail:
			r.state = {"Sent": "sent", "Error": "failed"}.get(r.mail.status, "queued")
			r.email_error = "The mail server refused the email." if r.state == "failed" else None
		elif r.emailed_on:
			r.state, r.email_error = "unclear", "The email was made, but its record was deleted from the Email Queue. The employee may have received it."
		elif r.email_error:
			r.state = "failed"
		else:
			r.state = "waiting" if r.address else "no_address"
	return rows


def _lost(submission, rows):
	"""Emails that were never made and that no job is going to make."""
	if not any(r.state == "waiting" for r in rows):
		return False
	try:
		return not is_job_enqueued(_job(submission))
	except RedisError:
		return False


def status(doc):
	if doc.status != "Completed":
		return None
	rows = _rows(doc.name)
	count = {s: sum(r.state == s for r in rows) for s in ("waiting", "queued", "sent", "failed", "unclear", "no_address")}
	on, lost = bool(enabled()), _lost(doc.name, rows)
	return {
		"enabled": on, **count, "lost": lost, "can_retry": on and access.can("submit") and bool(count["failed"] or lost),
		"problems": [{"employee_name": r.employee_name, "reason": r.email_error or "No preferred email address on the employee."} for r in rows if r.state in ("failed", "unclear", "no_address")],
	}


def retry(submission):
	"""Send again what is known not to have been sent. Never submits anything."""
	from st_automation.payroll import preflight

	preflight.require(frappe.db.get_value("Payroll Submission", submission, "payroll_entry"))
	if not enabled():
		frappe.throw("Payslip emails are switched off in Payroll Settings.")
	frappe.db.commit()
	doc = frappe.get_doc("Payroll Submission", submission, for_update=True)  # a second administrator waits here, then sees the result of the first
	rows = _rows(doc.name) if doc.status == "Completed" else []
	again = [r for r in rows if r.state == "failed" or (r.state == "waiting" and _lost(doc.name, rows))]
	if not again:
		frappe.throw("There is no payslip email to send again.")
	for r in again:
		if r.mail:  # the queued email still has the PDF: let the mail queue send that one again
			frappe.db.set_value("Email Queue", r.mail.name, {"status": "Not Sent", "retry": 0, "error": None})
		elif r.email_error:
			frappe.db.set_value(_ROW, r.name, "email_error", None, update_modified=False)
	frappe.db.commit()
	start(submission)
	return len(again)
