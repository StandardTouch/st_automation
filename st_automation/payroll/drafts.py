"""Draft payroll without side effects on loans.

HRMS raises loan demands, interest and ledger entries as soon as it drafts a slip, for every
instalment up to the period end. Drafting a month that is not over therefore changes loans, and
drafting twice gives a different net pay.

Here HRMS calculates each slip, loans included, in a transaction that is always rolled back. The
finished slip is then stored exactly as calculated. Its own fields (net pay, loan repayment, totals,
print) are the reviewed amounts: there is no second set of projected figures.
"""
from contextlib import contextmanager

import json

import frappe
from frappe.utils import CallbackManager, add_days, flt, getdate, nowdate, strip_html
from rq.timeouts import JobTimeoutException

from st_automation.payroll import access, eligibility, exclusions, period, reconcile
from st_automation.payroll.extensions import loan_scope, service, share_loan
from st_automation.payroll.lock import payroll_lock


def plan(company, start_date, end_date, snapshot, acknowledged_excluded=None, cost_center=None, employees=None):
	"""Check the request against the current records. Returns (Payroll Entry values, employees).

	Without `employees`: everyone payable who has no slip and is not excluded. With `employees`: a
	supplementary payroll for exactly these, once the main payroll is officially completed.
	"""
	access.require_payroll("prepare", company)
	start, end = checked_period(company, start_date, end_date)
	chosen = list(dict.fromkeys(eligibility.as_list(employees)))
	if employees is not None and not chosen:
		frappe.throw("Select at least one employee.")
	before = reconcile.period_state(company, start, end)
	people = eligibility.evaluate(company, start, end, before["rows"])
	if chosen:  # only these are paid, so nobody else needs to be acknowledged
		acknowledged_excluded = [e["name"] for e in people["excluded"]]
	problem = eligibility.confirmation_error(people, people["snapshot"], snapshot, acknowledged_excluded)
	if problem:
		frappe.throw(problem)
	# Any further run beside live salary slips is supplementary.
	run_type = "Supplementary" if before["rows"] else "Main"
	if (chosen or (people["pending"] and run_type == "Supplementary")) and not access.can("prepare_supplementary"):
		frappe.throw(
			"Salary slips already exist for this period. Only a Payroll Manager, HR Manager or "
			"System Manager can prepare a supplementary payroll.",
			frappe.PermissionError,
		)
	if chosen or people["pending"]:
		refuse_beside_open_payroll(before)
	if chosen:
		pending = _supplementary(chosen, before, people)
	elif people["pending"] and before["main_completed"]:
		frappe.throw("The main payroll of this period is completed. Select the employees for a supplementary payroll under Pending Employees.")
	else:
		pending = people["pending"]
		if not pending and not before["rows"]:
			frappe.throw("Every payable employee is excluded from this payroll. Re-include at least one employee first.")
	return {
		"company": company, "start_date": start, "end_date": end, "cost_center": cost_center, "st_run_type": run_type,
		"st_original_entry": before["main_entry"],
	}, pending


def refuse_beside_open_payroll(state):
	"""No new slips that could never be submitted."""
	if state["main_blocked"]:
		frappe.throw(
			f"Payroll {state['main_blocked']} of this period was not prepared in HR Operations and is not completed. "
			"A supplementary payroll beside it cannot be submitted. Complete or cancel that payroll in Desk first."
		)


def _supplementary(chosen, state, people):
	if not state["main_completed"]:
		frappe.throw("A supplementary payroll opens after the main payroll of this period is officially completed. Until then, re-include the employee.")
	open_now = {e["name"] for e in people["eligible"] if e["state"] in ("Ready", "Excluded")}
	refused = [name for name in chosen if name not in open_now]
	if refused:
		frappe.throw(f"Not available for a supplementary payroll of this company and period: {', '.join(refused)}. They have a salary slip already or are not payable.")
	return chosen


def generate(company, start_date, end_date, snapshot, acknowledged_excluded=None, cost_center=None, employees=None, progress=None):
	"""Create draft slips for the employees of `plan`. Saved in one transaction."""
	request = (company, start_date, end_date, snapshot, acknowledged_excluded, cost_center, employees)
	access.require_payroll("prepare", company)
	with payroll_lock(company):
		values, pending = plan(*request)
		if not pending:
			return {"payroll_entry": None, "created": 0, "failed": [], "run_type": None}
		with service():
			calculated, failed = calculate(values, pending, progress)
			# Calculating takes time and reads current records: the confirmed preview must still hold.
			plan(*request)
			if not calculated:
				frappe.throw(f"No salary slip could be calculated. {failed[0]['employee_name']}: {failed[0]['error']}")
			if progress:
				progress(len(pending), len(pending), "Saving draft salary slips")
			for f in failed:
				frappe.log_error(title="Payroll draft not created", message=f"{f['employee']}: {f['error']}")
			entry = store(values, calculated, failed)
			if employees:
				exclusions.supplementary_drafted(entry)
		frappe.db.commit()
		return {"payroll_entry": entry.name, "created": len(calculated), "failed": failed, "run_type": values["st_run_type"]}


def store(values, calculated, failed=()):
	"""Save a new run with its calculated slips. The caller commits."""
	entry = _new_entry(values, list(calculated))
	entry.st_failed = json.dumps([{k: f[k] for k in ("employee", "error")} for f in failed]) if failed else None
	entry.flags.st_calculated = calculated
	entry.insert(ignore_permissions=True)
	entry.submit()
	return entry


def insert_slip(result, entry):
	slip = frappe.get_doc({**result, "payroll_entry": entry})
	# HRMS validated and calculated this slip a moment ago. Validating again would read the loans
	# without the instalments that were undone, and store a smaller deduction.
	slip.flags.ignore_validate = True
	return slip.insert(ignore_permissions=True).name


def insert_slips(entry):
	"""Called by the Payroll Entry while it is being submitted (see ManagedPayrollEntry)."""
	for result in entry.flags.st_calculated.values():
		insert_slip(result, entry.name)
	entry.db_set({"salary_slips_created": 1, "status": "Submitted", "error_message": ""})


def changed_amounts(payroll_entry):
	"""Draft slips of a managed run that HRMS would calculate differently now.

	Compares amounts, not sources, so it notices any change that matters: structure, assignment,
	attendance, leave, additional salary, loan demands and repayments, payroll settings. Submission
	must refuse a run for which this is not empty. Writes nothing, but rolls back the current
	transaction: call it before anything else is changed.
	"""
	entry = frappe.get_doc("Payroll Entry", payroll_entry)
	changes = []
	with service():
		for name in frappe.get_all("Salary Slip", {"payroll_entry": entry.name, "docstatus": 0}, pluck="name", order_by="name"):
			slip = frappe.get_doc("Salary Slip", name)
			try:
				difference = differences(slip.as_dict(), calculate_in(entry.name, slip.employee, name))
			except Exception as e:
				frappe.clear_messages()
				difference = {"error": strip_html(str(e))}
			if difference:
				changes.append({"salary_slip": name, "employee": slip.employee, "changes": difference})
	return changes


def calculate_in(entry, employee, replaces=None, nested=False):
	"""Calculate one slip for an existing run, as if the slip it replaces did not exist. Rolls back:
	the whole transaction, or with `nested` only what happened here."""
	with undone(nested):
		if replaces:
			# HRMS allows one slip per employee and period. No other connection ever sees it missing.
			frappe.db.delete("Salary Slip", {"name": replaces})
		return _calculate_slip(frappe.get_doc("Payroll Entry", entry), employee)


def differences(stored, current):
	"""{amount: [stored, current]} for every amount that is not the same on both slips."""
	stored, current = _amounts(stored), _amounts(current)
	return {k: [stored.get(k), current.get(k)] for k in {**stored, **current} if stored.get(k) != current.get(k)}


def _amounts(slip):
	out = {f: flt(slip.get(f), 6) for f in (
		"gross_pay", "total_deduction", "total_loan_repayment", "net_pay", "rounded_total",
		"total_working_days", "payment_days", "leave_without_pay", "absent_days",
	)}
	for table, label, amount in (("earnings", "salary_component", "amount"), ("deductions", "salary_component", "amount"),
			("employer_contributions", "salary_component", "amount"), ("loans", "loan", "total_payment")):
		for row in slip.get(table) or []:
			key = f"{table}: {row.get(label)}"
			out[key] = flt(out.get(key, 0) + flt(row.get(amount)), 6)
	for row in slip.get("loans") or []:
		for part in ("principal_amount", "interest_amount"):
			key = f"loans: {row.get('loan')}: {part}"
			out[key] = flt(out.get(key, 0) + flt(row.get(part)), 6)
	return out


def checked_period(company, start_date, end_date):
	from erpnext.accounts.utils import get_fiscal_year

	start, end = period.month(start_date, end_date)
	for day in (start, end):
		if not get_fiscal_year(day, company=company, raise_on_missing=False):
			frappe.throw(f"No active Fiscal Year covers {day} for {company}. Create or extend the Fiscal Year, then run payroll again.")
	if not frappe.db.get_value("Company", company, "default_payroll_payable_account"):
		frappe.throw(f"Set the Default Payroll Payable Account of {company} in the Company master, then run payroll again.")
	return start, end


def loan_filters(company, employees):
	"""The loans HRMS deducts from a salary slip."""
	return {
		"applicant_type": "Employee", "applicant": ["in", employees], "company": company,
		"docstatus": 1, "repay_from_salary": 1, "status": ["!=", "Closed"],
	}


def calculate(values, employees, progress=None):
	"""Let HRMS calculate every slip and undo it. One short transaction for each employee, so rows
	that Lending and the naming series lock are not held for the whole run."""
	calculated, failed = {}, []
	for i, employee in enumerate(employees):
		if progress:
			progress(i, len(employees), "Calculating salary slips")
		try:
			with undone():
				entry = _new_entry(values, [employee])
				entry.insert(ignore_permissions=True)
				calculated[employee] = _calculate_slip(entry, employee)
		except JobTimeoutException:
			raise
		except Exception as e:
			frappe.clear_messages()
			failed.append({
				"employee": employee,
				"employee_name": frappe.db.get_value("Employee", employee, "employee_name"),
				"error": strip_html(str(e) or type(e).__name__)[:200],
			})
	return calculated, failed


def _calculate_slip(entry, employee):
	"""The complete slip as HRMS calculates it. Must run inside `undone`."""
	loans = salary_loans(entry.company, [employee])
	for loan in loans:
		open_loan(loan, entry.end_date)
	slip = _new_slip(entry, employee)
	with loan_scope(loans):
		catch_up(loans, entry.end_date)
		slip.insert(ignore_permissions=True)
		if loans:
			# The first pass read the loans before it raised the demands: read them again.
			slip.set("loans", [])
			slip.save(ignore_permissions=True)
	slip.st_projected_loan = flt(slip.get("total_loan_repayment"))
	return {k: v for k, v in slip.as_dict(no_default_fields=True).items() if not k.startswith("__")} | {"doctype": "Salary Slip"}


def salary_loans(company, employees):
	return frappe.get_all("Loan", loan_filters(company, employees), pluck="name", order_by="name") if frappe.db.exists("DocType", "Loan") else []


def catch_up(loans, end_date):
	"""Raise the instalments that are due by now. HRMS posts interest first and instalments after, so
	if the daily job of Lending is behind, it would miss the penalty days that already passed."""
	if not loans or not frappe.db.exists("DocType", "Process Loan Demand"):
		return
	from lending.loan_management.doctype.process_loan_demand.process_loan_demand import process_daily_loan_demands

	for loan in frappe.get_all("Loan", {"name": ["in", loans], "is_term_loan": 1}, ["name", "loan_product"]):
		process_daily_loan_demands(min(getdate(end_date), getdate(nowdate())), loan.loan_product, loan.name)


def open_loan(name, end_date, action="prepare"):
	"""Lending asks for read permission on each loan it calculates, and has no other way in. Payroll
	roles have no such right, so the loan is shared with the session user inside the transaction. The
	share is never committed: drafting undoes it, submission removes it before the commit."""
	doc = frappe.get_doc("Loan", name)
	access.require_document(action, doc)
	misdated = frappe.get_all("Loan Demand", {
		"loan": name, "docstatus": 1, "demand_type": ["in", ["Penalty", "Additional Interest"]],
		"demand_date": ["between", [add_days(nowdate(), 1), end_date]], "outstanding_amount": [">", 0],
	}, pluck="name", limit=1)
	if misdated:
		frappe.throw(f"Loan {name} already carries penalties for days that have not passed, such as {misdated[0]}. Correct them in Lending first.")
	if not frappe.has_permission("Loan", "read", doc=doc):
		return share_loan(name)


@contextmanager
def undone(nested=False):
	"""Undo everything in the block, including what it queued for after the commit."""
	# Frappe keeps webhooks and browser updates in these lists and sends them after a commit.
	outbox = {k: getattr(frappe.local, k) for k in ("_webhook_queue", "_realtime_log") if hasattr(frappe.local, k)}
	for k in outbox:
		delattr(frappe.local, k)
	try:
		with _undone(nested):
			yield
	finally:
		for k in ("_webhook_queue", "_realtime_log"):
			if hasattr(frappe.local, k):
				delattr(frappe.local, k)
			if k in outbox:
				setattr(frappe.local, k, outbox[k])


@contextmanager
def _undone(nested):
	if not nested:
		try:
			yield
		finally:
			frappe.db.rollback()
		return
	# A rollback to a savepoint keeps the queued callbacks, so the block gets its own.
	db = frappe.local.db
	queued = db.before_commit, db.after_commit
	db.before_commit, db.after_commit = CallbackManager(), CallbackManager()
	db.savepoint("st_payroll_nested")
	try:
		yield
	finally:
		db.before_commit, db.after_commit = queued
		db.rollback(save_point="st_payroll_nested")


def _new_entry(values, employees):
	company = frappe.get_cached_doc("Company", values["company"])
	entry = frappe.new_doc("Payroll Entry")
	entry.update({
		**values,
		"st_managed": 1,
		"cost_center": values["cost_center"] or company.cost_center,
		"payroll_frequency": "Monthly",
		"posting_date": values["end_date"],
		"currency": company.default_currency,
		"exchange_rate": 1,
		"payroll_payable_account": company.default_payroll_payable_account,
		"deduct_tax_for_unsubmitted_tax_exemption_proof": 1,
	})
	for employee in employees:
		entry.append("employees", {"employee": employee})
	entry.update_employees_with_withheld_salaries()
	entry.flags.ignore_permissions = True
	return entry


def _new_slip(entry, employee):
	"""The same values HRMS uses in create_salary_slips_for_employees."""
	return frappe.get_doc({
		"doctype": "Salary Slip",
		"employee": employee,
		"payroll_entry": entry.name,
		**{f: entry.get(f) for f in (
			"company", "start_date", "end_date", "posting_date", "payroll_frequency", "currency",
			"exchange_rate", "salary_slip_based_on_timesheet", "deduct_tax_for_unsubmitted_tax_exemption_proof",
		)},
	})
