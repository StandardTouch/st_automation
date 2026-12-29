"""Official submission of one managed payroll run.

One transaction under the company lock: every approved draft is checked against the current records and
submitted with the native lifecycle (which books its loan repayments), HRMS books the accrual, everything
is read back, and the attempt itself is marked Completed. Then one commit. Whatever goes wrong before it
undoes all of it, so an attempt that is not Completed in the database has changed nothing.

A Payroll Entry is submitted while its drafts are made. It is not submitted again here.
"""
import json

import frappe
from frappe.utils import flt, now_datetime, strip_html, time_diff_in_seconds

from st_automation.payroll import access, drafts, exclusions, jobs, payslips, preflight, verification
from st_automation.payroll.extensions import loan_scope, service, without_native_email
from st_automation.payroll.lock import is_locked, payroll_lock
from st_automation.stautomation.doctype.payroll_submission.payroll_submission import ACTIVE

DOCTYPE = "Payroll Submission"
_INTERRUPTED = "The server stopped before the submission was finished. The database undid everything, so nothing was submitted. Start it again."
_LOAN_DOCUMENTS = ("Loan Demand", "Loan Interest Accrual")


class ChangedAmounts(frappe.ValidationError):
	pass


def start(name, snapshot):
	"""Confirm the submission of a run. Returns {submission, job}: finished, or running in the background.
	A run that is already submitted answers with its result."""
	company = preflight.require(name)
	with payroll_lock(f"{company} (start)"):  # two confirmations at once must not both pass the checks
		done = frappe.db.get_value(DOCTYPE, {"payroll_entry": name, "status": "Completed"})
		if done:
			return {"submission": done, "job": None, "repeated": True}
		jobs.refuse_if_active(company)
		_settle(company, name)
		entry, slips, state, people = preflight.context(name)
		data = preflight.approved(entry, slips, people["exclusions"])
		_refuse(preflight.problems(entry, slips, state, people))
		if not snapshot or snapshot != preflight.snapshot_of(data):
			frappe.throw("The payroll changed since you reviewed it. Check the current figures and confirm again.")
		record = _create(entry, slips, data, snapshot, sum(x.status == "Excluded" for x in people["exclusions"].values()))
		frappe.db.commit()
	if not jobs.needed(company, [s.employee for s in slips]):
		execute(record)
		return {"submission": record, "job": None}
	try:
		return {"submission": record, "job": jobs.start(company, entry.start_date, entry.end_date, submission=record)}
	except Exception as e:
		mark_failed(record, _text(e))
		raise


def _refuse(blockers):
	if blockers:
		more = f" ({len(blockers) - 1} more problem(s))" if len(blockers) > 1 else ""
		frappe.throw(blockers[0]["message"] + more)


def _settle(company, name):
	"""An attempt that nobody is working on any more has saved nothing: close it."""
	for r in frappe.get_all(DOCTYPE, filters={"payroll_entry": name, "status": ["in", ACTIVE]}, fields=["name", "status", "confirmed_on"]):
		if not _interrupted(company, r):
			frappe.throw(f"Payroll for {company} is already being processed. Wait for it to finish, then refresh.")
		mark_failed(r.name, _INTERRUPTED)


def _interrupted(company, record):
	return not (is_locked(company) or jobs.works_on(company, record.name)
		or (record.status == "Queued" and time_diff_in_seconds(now_datetime(), record.confirmed_on) < 30))


def _create(entry, slips, data, snapshot, excluded):
	t = preflight.totals(entry, slips)
	with service():
		return frappe.get_doc({
			"doctype": DOCTYPE, "status": "Queued", "company": entry.company, "payroll_entry": entry.name, "run_type": entry.st_run_type,
			"start_date": entry.start_date, "end_date": entry.end_date, "currency": entry.currency, "confirmed_by": frappe.session.user, "confirmed_on": now_datetime(),
			"retry_of": frappe.db.get_value(DOCTYPE, {"payroll_entry": entry.name, "status": "Failed"}, order_by="creation desc"),
			"snapshot": snapshot, "approved": json.dumps(data), "excluded_count": excluded,
			**{f: t[f] for f in ("employee_count", "gross_pay", "deductions", "loan_repayment", "employer_contribution", "net_pay")},
		}).insert(ignore_permissions=True).name


def execute(record, progress=None):
	"""Carry out a confirmed submission as the session user. Safe to call twice."""
	progress = progress or (lambda done, total, stage: None)
	company, name = frappe.db.get_value(DOCTYPE, record, ["company", "payroll_entry"])
	try:
		with payroll_lock(company):
			doc = frappe.get_doc(DOCTYPE, record, for_update=True)
			if doc.status == "Completed":
				return record
			if doc.status != "Queued":
				frappe.throw(_INTERRUPTED if doc.status == "Processing" else f"This submission is {doc.status.lower()}. Start a new one.")
			progress(0, 0, "Validating payroll")
			preflight.require(name)
			_update(doc, status="Processing", started_on=now_datetime())
			frappe.db.commit()
			_post(doc, progress)
			frappe.db.commit()
	except Exception as e:
		frappe.db.rollback()
		# The attempt is part of the transaction, so it tells whether an unclear commit went through.
		if frappe.db.get_value(DOCTYPE, record, "status") != "Completed":
			mark_failed(record, _text(e), getattr(e, "changes", None))
			raise
		frappe.log_error(title="Payroll submitted, error afterwards", message=frappe.get_traceback())
	payslips.start(record)
	return record


def _post(record, progress):
	"""The financial transaction. The caller commits, or rolls back everything."""
	name, approved = record.payroll_entry, json.loads(record.approved)
	employees = [e["employee"] for e in approved["employees"]]
	lending = frappe.db.exists("DocType", "Loan")
	frappe.db.rollback()
	# Locked before the first plain read, so a repayment that is being booked right now is either seen or waits.
	frappe.db.sql("select name from `tabSalary Slip` where name in %s for update", ([e["salary_slip"] for e in approved["employees"]],))
	known = [x[0] for e in approved["employees"] for x in e["loans"]]
	loans = sorted({n for f in (drafts.loan_filters(record.company, employees), {"name": ["in", known or [""]]}) for (n,) in frappe.db.get_values("Loan", f, "name", order_by="name", for_update=True)}) if lending else []
	entry, slips, state, people = preflight.context(name)
	if preflight.snapshot_of(preflight.approved(entry, slips, people["exclusions"])) != record.snapshot:
		frappe.throw("The payroll changed after it was confirmed. Check the current figures and confirm again.")
	_refuse(preflight.problems(entry, slips, state, people))

	with service(), loan_scope(loans), without_native_email():
		shares = [drafts.open_loan(loan, entry.end_date, "submit") for loan in loans]
		before = _loan_documents(loans)
		principal = dict(frappe.get_all("Loan", filters={"name": ["in", loans]}, fields=["name", "total_principal_paid"], as_list=True)) if loans else {}
		_raise_and_compare(entry, slips, loans, progress)
		_submit(slips, progress)
		progress(0, 0, "Creating salary accrual accounting")
		journals = _accrue(name, slips)
		progress(0, 0, "Verifying financial records")
		documents = verification.verify(entry, slips, journals, principal)
		frappe.db.delete("DocShare", {"name": ["in", [x for x in shares if x] or [""]]})
		_finish(record, entry, slips, documents, {d: sorted(set(v) - set(before[d])) for d, v in _loan_documents(loans).items()})
		progress(0, 0, "Completing payroll")


def _raise_and_compare(entry, slips, loans, progress):
	"""Raise what falls due in the period, then calculate every slip again in this transaction. What is
	submitted below was therefore checked against the same reading of the records."""
	from hrms.payroll.doctype.salary_slip.salary_slip_loan_utils import process_loan_interest_accrual_and_demand

	owner = dict(frappe.get_all("Loan", filters={"name": ["in", loans]}, fields=["name", "applicant"], as_list=True)) if loans else {}
	changes = []
	for i, s in enumerate(slips):
		mine = [x for x in loans if owner[x] == s.employee]
		progress(i, len(slips), "Verifying loan deductions" if mine else "Checking salary changes")
		slip = frappe.get_doc("Salary Slip", s.name)
		if mine:
			drafts.catch_up(mine, entry.end_date)
			process_loan_interest_accrual_and_demand(slip)
		try:
			difference = drafts.differences(slip.as_dict(), drafts.calculate_in(entry.name, s.employee, s.name, nested=True))
		except frappe.ValidationError as e:
			frappe.clear_messages()
			difference = {"error": strip_html(str(e))}
		if difference:
			changes.append({"salary_slip": s.name, "changes": difference})
	if changes:
		error = ChangedAmounts(f"The pay of {len(changes)} employee(s) changed since the review. Nothing was submitted. Review the changes and recalculate the drafts.")
		error.changes = preflight.explain(changes, slips)
		raise error


def _submit(slips, progress):
	for i, s in enumerate(slips):
		progress(i, len(slips), "Submitting salary slips and loan repayments" if any(x.loans for x in slips) else "Submitting salary slips")
		slip = frappe.get_doc("Salary Slip", s.name)
		reviewed = slip.as_dict()
		slip.flags.ignore_permissions = True  # access was decided for the whole company payroll
		slip.submit()
		if drafts.differences(reviewed, slip.as_dict()):
			frappe.throw(f"{s.employee_name}: the pay changed while salary slip {s.name} was being submitted. Review it and try again.")


def _accrue(name, slips):
	entry = frappe.get_doc("Payroll Entry", name)
	entry.flags.ignore_permissions = True
	entry.make_accrual_jv_entry(slips)
	entry.db_set({"salary_slips_submitted": 1, "status": "Submitted", "error_message": ""})
	return entry.flags.st_journals or []


def _loan_documents(loans):
	return {d: frappe.get_all(d, filters={"loan": ["in", loans], "docstatus": 1}, pluck="name") if loans else [] for d in (_LOAN_DOCUMENTS if loans else ())}


def _finish(record, entry, slips, documents, raised):
	exclusions.resolve(entry, {s.employee: s.name for s in slips}, record.name)
	for doctype, name, purpose, slip, loan, amount in documents:
		record.append("documents", {"document_type": doctype, "document_name": name, "purpose": purpose, "loan": loan, "amount": flt(amount),
			"employee": slip.employee if slip else None, "salary_slip": slip.name if slip else None})
	_update(record, status="Completed", completed_on=now_datetime(), submitted_count=len(slips), loan_documents=json.dumps(raised) if any(raised.values()) else None)


def _update(record, **values):
	with service():
		record.update(values)
		record.save(ignore_permissions=True)


def mark_failed(record, error, changes=None):
	"""Close an attempt in a transaction of its own. Never touches a completed one."""
	frappe.db.rollback()
	doc = frappe.get_doc(DOCTYPE, record, for_update=True)
	if doc.status in ACTIVE:
		_update(doc, status="Failed", completed_on=now_datetime(), error=error[:1000], changes=json.dumps(changes) if changes else None)
	frappe.db.commit()


def mark_cancelled(record):
	doc = frappe.get_doc(DOCTYPE, record, for_update=True)
	if doc.status != "Queued":
		frappe.throw("The payroll submission has started and can no longer be cancelled.")
	_update(doc, status="Cancelled", completed_on=now_datetime())
	frappe.db.commit()


def _text(error):
	return strip_html(str(error)) or type(error).__name__


def history(company, start_date, end_date):
	"""Attempts of a period, newest first. One that nobody is working on is shown as failed."""
	rows = frappe.get_all(DOCTYPE, filters={"company": company, "start_date": start_date, "end_date": end_date}, order_by="creation desc", fields=[
		"name", "payroll_entry", "run_type", "status", "confirmed_by", "confirmed_on", "started_on", "completed_on", "error", "changes", "retry_of", "currency", "employee_count",
		"excluded_count", "submitted_count", "gross_pay", "deductions", "loan_repayment", "employer_contribution", "net_pay"])
	for r in rows:
		if r.status in ACTIVE and _interrupted(company, r):
			r.update(status="Failed", error=_INTERRUPTED)
		r.changes = json.loads(r.changes or "[]")
	return rows


def details(name):
	"""A completed submission for the result screen, read back from the documents."""
	doc = frappe.get_doc(DOCTYPE, name)
	access.require_document("view", doc)
	access.require_payroll("view", doc.company)
	ledger = access.can("view_accounting")
	documents = {}
	for d in doc.documents:
		if d.document_type == "Loan Repayment" and not access.can("view_loans") or d.document_type == "Journal Entry" and not ledger:
			continue
		documents.setdefault(d.document_type, []).append({"name": d.document_name, "purpose": d.purpose, "employee": d.employee, "loan": d.loan, "amount": d.amount})
	readable = {t: frappe.has_permission(t, "read") for t in (*documents, "Payroll Entry")}
	names = lambda t: [d["name"] for d in documents.get(t, [])]  # noqa: E731
	return {
		"name": doc.name, "documents": documents, "loan_documents": json.loads(doc.loan_documents or "{}") if access.can("view_loans") else {}, "can_open": readable, "payslips": payslips.status(doc),
		"ledger": [{"voucher_type": t, "lines": preflight.ledger_lines(t, names(t))} for t in ("Journal Entry", "Loan Repayment") if names(t)] if ledger else [],
	}
