"""Payslip emails of a completed submission: the native HRMS email with the PDF, once for each slip.

HRMS would send it while the slip is being submitted, before anybody knows that the payroll holds. So it
runs in a job of its own after the commit. Nothing here can change the payroll.
"""
import frappe
from frappe.utils import cint, now_datetime, strip_html, time_diff_in_seconds

from st_automation.payroll import access

_ROW = "Payroll Submission Document"
# shortcut: HRMS hands the email to a second job. If that job waits longer than this, the payslip shows as
# failed and a retry can send it twice. Ask the queue itself if workers ever lag that far behind.
_GRACE = 600


def enabled():
	return cint(frappe.db.get_single_value("Payroll Settings", "email_salary_slip_to_employee", cache=False))


def start(submission):
	"""After a successful submission. A problem here is only logged and shown."""
	if not enabled():
		return
	try:
		frappe.enqueue("st_automation.payroll.payslips.send", queue="long", timeout=3600, job_id=f"st_payslips_{submission}", deduplicate=True, submission=submission)
	except Exception:
		frappe.log_error(title="Payslip emails could not be queued", message=frappe.get_traceback())


def send(submission):
	"""Worker entry point. Not whitelisted. Queues the email of every slip that has none."""
	for row in _rows(submission):
		if row.queue or row.emailed_on or row.email_error or not row.address:
			continue
		# Marked and committed first: an interrupted job may leave one payslip to a manual retry, but never
		# sends one twice. The payroll itself was committed long before.
		frappe.db.set_value(_ROW, row.name, {"emailed_on": now_datetime(), "email_error": None}, update_modified=False)
		frappe.db.commit()
		try:
			frappe.get_doc("Salary Slip", row.document_name).email_salary_slip()
		except Exception as e:
			frappe.db.rollback()
			frappe.db.set_value(_ROW, row.name, {"emailed_on": None, "email_error": strip_html(str(e))[:500] or type(e).__name__}, update_modified=False)
			frappe.log_error(title="Payslip email failed", message=frappe.get_traceback())
		frappe.db.commit()


def _rows(submission):
	"""Slips with the state of their email: waiting, queued, sent, failed or no_address."""
	rows = frappe.db.sql(
		f"""select d.name, d.document_name, d.employee, d.emailed_on, d.email_error, s.docstatus, s.employee_name, e.prefered_email as address,
			p.completed_on,
			(select q.status from `tabEmail Queue` q where q.reference_doctype = 'Salary Slip' and q.reference_name = d.document_name order by q.creation desc limit 1) as queue
		from `tab{_ROW}` d join `tabPayroll Submission` p on p.name = d.parent join `tabSalary Slip` s on s.name = d.document_name join `tabEmployee` e on e.name = d.employee
		where d.parent = %s and d.document_type = 'Salary Slip' and s.docstatus = 1 order by d.idx""", submission, as_dict=True)
	for r in rows:
		if r.queue:
			r.state = {"Sent": "sent", "Error": "failed", "Expired": "failed"}.get(r.queue, "queued")
			r.email_error = r.email_error or ("The mail server refused the email." if r.state == "failed" else None)
		elif not r.address:
			r.state = "no_address"
		elif r.email_error:
			r.state = "failed"
		elif not r.emailed_on:
			r.state = "waiting"
		else:
			r.state = "queued"
		if not r.queue and r.state in ("waiting", "queued") and time_diff_in_seconds(now_datetime(), r.emailed_on or r.completed_on) > _GRACE:
			r.state, r.email_error = "failed", "The email was never queued."
	return rows


def status(doc):
	if doc.status != "Completed":
		return None
	rows = _rows(doc.name)
	count = {s: sum(r.state == s for r in rows) for s in ("waiting", "queued", "sent", "failed", "no_address")}
	on = bool(enabled())
	return {
		"enabled": on, **count, "can_retry": on and access.can("submit") and bool(count["failed"]),
		"problems": [{"employee_name": r.employee_name, "reason": r.email_error if r.state == "failed" else "No preferred email address on the employee."} for r in rows if r.state in ("failed", "no_address")],
	}


def retry(submission):
	"""Queue the emails that failed or were never made. Never submits anything."""
	from st_automation.payroll import preflight

	doc = frappe.get_doc("Payroll Submission", submission)
	preflight.require(doc.payroll_entry)
	if not enabled():
		frappe.throw("Payslip emails are switched off in Payroll Settings.")
	rows = [r for r in _rows(doc.name) if r.state == "failed"]
	if doc.status != "Completed" or not rows:
		frappe.throw("There is no payslip email to send again.")
	for r in rows:
		if r.queue:  # the queued email still has the PDF: let the mail queue send that one again
			for q in frappe.get_all("Email Queue", filters={"reference_doctype": "Salary Slip", "reference_name": r.document_name, "status": ["in", ["Error", "Expired"]]}, pluck="name", order_by="creation desc", limit=1):
				frappe.db.set_value("Email Queue", q, {"status": "Not Sent", "retry": 0, "error": None})
		else:
			frappe.db.set_value(_ROW, r.name, {"emailed_on": None, "email_error": None}, update_modified=False)
	frappe.db.commit()
	start(submission)
	return len(rows)
