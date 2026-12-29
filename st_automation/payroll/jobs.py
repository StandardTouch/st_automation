"""Draft generation and official submission in a background worker, for runs that could outlast a web request.

The worker calls the same `drafts.generate` or `submission.execute`, as the user who started it: roles, User
Permissions, the confirmed snapshot and the company lock are all checked again there. Everything is saved in
one transaction at the end, so a job either did everything it reports or saved nothing. The progress
kept in Redis is only information. It never decides what exists: that is always read from the documents.
"""
import frappe
from frappe.utils import cint, now_datetime, strip_html, time_diff_in_seconds
from frappe.utils.background_jobs import get_job, get_queue, get_workers, is_job_enqueued

from st_automation.payroll import drafts
from st_automation.payroll.lock import is_locked, payroll_lock

# Rough upper estimates. A loan is slow when Lending has not posted its penalty days yet.
_SLIP_SECONDS, _LOAN_SECONDS, _WEB_SECONDS = 0.25, 5, 20
_TIMEOUT = 3600
_ACTIVE = ("queued", "running")


def needed(company, employees):
	loans = frappe.db.count("Loan", drafts.loan_filters(company, employees)) if frappe.db.exists("DocType", "Loan") else 0
	return len(employees) * _SLIP_SECONDS + loans * _LOAN_SECONDS > _WEB_SECONDS


def _key(company):
	return f"st_payroll_job|{company}"


def _save(job, **values):
	job.update(values, updated_on=str(now_datetime()))
	frappe.cache.set_value(_key(job["company"]), job, expires_in_sec=86400)
	return job


def state(company):
	"""The last job of this company, or None."""
	job = frappe.cache.get_value(_key(company))
	if job and job["status"] in _ACTIVE and time_diff_in_seconds(now_datetime(), job["updated_on"]) > 30:
		# A running job holds the company lock, which the database frees when the worker dies.
		alive = is_job_enqueued(job["id"]) and (job["status"] == "queued" or is_locked(company))
		if not alive:
			job = {**job, **(_submitted(job) or {"status": "failed", "error": "The background job stopped before it finished. No salary slip was saved. Start it again."})}
	if job and job["status"] == "queued" and not get_workers(get_queue("long")):
		job = {**job, "no_worker": True, "stage": "No background worker is running for long jobs, so this has not started. It starts by itself once an administrator starts one."}
	return job


def _submitted(job):
	"""What the database says about the submission of a job that stopped."""
	if not job.get("submission"):
		return None
	status, error = frappe.db.get_value("Payroll Submission", job["submission"], ["status", "error"])
	if status == "Completed":
		return {"status": "done", "stage": "Finished", "error": None}
	return {"status": "failed", "error": error or "The background job stopped before it finished. The database undid everything, so nothing was submitted. Start it again."}


def is_active(company):
	job = state(company)
	return bool(job and job["status"] in _ACTIVE)


def works_on(company, submission):
	job = state(company)
	return bool(job and job["status"] in _ACTIVE and job.get("submission") == submission)


def cancel(company):
	"""Take back a run that has not started. A running one ends by itself: it saves everything or nothing."""
	job = state(company)
	if not job or job["status"] != "queued":
		frappe.throw("Only a payroll run that is still waiting can be cancelled.")
	queued = get_job(job["id"])
	if queued and queued.is_started:  # a worker took it a moment ago
		frappe.throw("The payroll run has just started and can no longer be cancelled.")
	if job.get("submission"):
		from st_automation.payroll import access, submission

		access.require("submit")
		submission.mark_cancelled(job["submission"])
	_save({k: v for k, v in job.items() if k != "no_worker"}, status="cancelled", stage="Cancelled")  # `run` reads this first
	if queued:
		queued.delete()


def refuse_if_active(company):
	if is_active(company):
		frappe.throw(f"Payroll for {company} is already being processed. Wait for it to finish, then refresh.")


def start(company, start_date, end_date, submission=None, **request):
	with payroll_lock(f"{company} (start)"):  # two requests at once must not both pass the check
		refuse_if_active(company)
		job = _save({
			"id": f"st_payroll_{frappe.generate_hash(length=12)}", "company": company, "status": "queued",
			"start_date": str(start_date), "end_date": str(end_date), "started_by": frappe.session.user,
			"kind": "submit" if submission else "prepare", "submission": submission, "done": 0, "total": 0, "stage": "Waiting for a background worker", "error": None, "outcome": None,
		})
		try:
			frappe.enqueue("st_automation.payroll.jobs.run", queue="long", timeout=_TIMEOUT, job_id=job["id"], job=job, request=request)
		except Exception:
			_save(job, status="failed", error="The background worker could not be reached. Nothing was started.")
			raise
	return job


def run(job, request):
	"""Worker entry point. Not whitelisted."""
	last = frappe.cache.get_value(_key(job["company"]))
	if last and (last["id"] != job["id"] or last["status"] == "cancelled"):
		return
	_save(job, status="running", stage="Validating payroll" if job.get("submission") else "Checking employees")
	progress = lambda done, total, stage: _save(job, done=done, total=total, stage=stage)  # noqa: E731
	try:
		if not cint(frappe.db.get_value("User", frappe.session.user, "enabled")):
			frappe.throw("The user who started this payroll is disabled.", frappe.PermissionError)
		if job.get("submission"):
			from st_automation.payroll import submission

			submission.execute(job["submission"], progress)
			outcome = None
		else:
			outcome = drafts.generate(job["company"], job["start_date"], job["end_date"], **request, progress=progress)
		_save(job, status="done", stage="Finished", outcome=outcome)
	except Exception as e:  # includes the timeout of the worker
		frappe.db.rollback()
		error = strip_html(str(e)) or type(e).__name__
		if job.get("submission"):
			from st_automation.payroll import submission

			submission.mark_failed(job["submission"], error)
		_save(job, status="failed", error=error)
		frappe.log_error(title="Payroll job failed", message=frappe.get_traceback())
