"""Changes to a payroll period that is under review: exclude, re-include, recalculate.

Each one runs under the company lock, needs the snapshot of the review the user is looking at, and
is saved in one transaction. A draft is never edited or deleted. It is discarded with the native
lifecycle, stays as a cancelled record, and a freshly calculated slip takes its place.
"""
from contextlib import contextmanager

import frappe
from frappe.utils import now_datetime

from st_automation.payroll import access, drafts, eligibility, exclusions, jobs, period, preflight, reconcile
from st_automation.payroll.extensions import loan_scope, service
from st_automation.payroll.lock import payroll_lock


def _review(company, start, end):
	state = reconcile.period_state(company, start, end)
	return state, eligibility.evaluate(company, start, end, state["rows"])


@contextmanager
def _correcting(action, company, start_date, end_date, snapshot):
	access.require_payroll(action, company)
	start, end = period.month(start_date, end_date)
	jobs.refuse_if_active(company)
	with payroll_lock(company):
		access.require_payroll(action, company)
		state, people = _review(company, start, end)
		_check(people, snapshot)
		with service():
			yield start, end, state, people
		frappe.db.commit()


def _check(people, snapshot):
	if not snapshot or snapshot != people["snapshot"]:
		frappe.throw("Employees or salary slips changed since this page was loaded. Review the current list and try again.")


def _discard(name):
	slip = frappe.get_doc("Salary Slip", name, for_update=True)
	slip.flags.ignore_permissions = True  # access was decided for the whole company payroll
	slip.discard()


def exclude(company, start_date, end_date, employees, reason, remarks=None, snapshot=None):
	"""Leave employees out of the period. All of them, or none if one cannot be excluded."""
	names = list(dict.fromkeys(eligibility.as_list(employees)))
	remarks = (remarks or "").strip()
	access.require_payroll("exclude", company)
	if not names:
		frappe.throw("Select at least one employee to exclude.")
	if reason not in exclusions.reasons():
		frappe.throw("Choose a reason for the exclusion.")
	if reason == "Other" and not remarks:
		frappe.throw("Enter remarks when the reason is Other.")
	with _correcting("exclude", company, start_date, end_date, snapshot) as (start, end, state, people):
		slips = {r["employee"]: r for r in state["rows"]}
		runs = {r["name"]: r for r in state["runs"]}
		eligible = {e["name"]: e for e in people["eligible"]}
		problems = [p for p in (_not_excludable(n, slips.get(n), eligible.get(n)) for n in names) if p]
		if problems:
			frappe.throw(" ".join(problems))
		for name in names:
			slip, before = slips.get(name), people["exclusions"].get(name)
			failed = state["failed"].get(name)
			if slip:
				stage = "Supplementary Draft" if runs[slip["payroll_entry"]]["run_type"] == "Supplementary" else "Draft Salary Slip"
			else:
				stage = "Failed Calculation" if failed else "Before Drafts"
			if before:  # its supplementary draft is being excluded
				exclusions.update(before.name, status="Excluded Again")
			exclusions.create(
				company=company, start_date=start, end_date=end, employee=name, stage=stage, reason=reason, remarks=remarks,
				employee_name=frappe.db.get_value("Employee", name, "employee_name"),
				payroll_entry=slip["payroll_entry"] if slip else (failed or {}).get("payroll_entry"),
				salary_slip=slip["salary_slip"] if slip else None,
			)
			if slip:
				_discard(slip["salary_slip"])
	return names


def discard_old_payroll(company, start_date, end_date, snapshot=None):
	"""Clear the period of runs and slips that were made outside this service and never reached accounting.

	Nothing is deleted, everything stays as a cancelled record. Cancelling a submitted slip also cancels
	its loan repayment through Lending, so the amount is owed again. All or nothing. Returns the slips."""
	with _correcting("exclude", company, start_date, end_date, snapshot) as (_start, end, state, _people):
		old = state["old_payroll"]
		if not old:
			frappe.throw("This period has no old payroll that can be discarded.")
		if old["submitted"] and not access.can("submit"):
			access.refuse("Only an HR Manager or System Manager can discard submitted salary slips.")
		booked = old["runs"] and frappe.db.get_value(
			"Journal Entry Account", {"reference_type": "Payroll Entry", "reference_name": ["in", old["runs"]], "docstatus": 1}, ["reference_name", "parent"])
		if booked:
			frappe.throw(f"Payroll {booked[0]} has the accounting entry {booked[1]} and cannot be discarded. Finance has to check it in Desk.")
		slips = [frappe.get_doc("Salary Slip", name, for_update=True) for name in old["slips"]]
		repaid = {d.loan: d.loan_repayment_entry for s in slips if s.docstatus.is_submitted() for d in s.get("loans") or [] if d.loan_repayment_entry}
		_check_repayments(repaid, end)
		before = {d.loan for d in preflight.loan_differences(company, list(repaid))}
		with loan_scope(repaid):
			for slip in slips:
				slip.flags.ignore_permissions = True  # access was decided for the whole company payroll
				slip.cancel() if slip.docstatus.is_submitted() else slip.discard()
		# A supplementary payroll that names a discarded run as its original would block the cancellation.
		for name in frappe.get_all("Payroll Entry", filters={"st_original_entry": ["in", old["runs"]], "docstatus": ["<", 2]}, pluck="name") if old["runs"] else ():
			frappe.get_doc("Payroll Entry", name, for_update=True).db_set("st_original_entry", None)
		for name in old["runs"]:
			entry = frappe.get_doc("Payroll Entry", name, for_update=True)
			entry.flags.ignore_permissions = True
			entry.discard() if entry.docstatus.is_draft() else entry.cancel()
		wrong = [name for name in repaid.values() if frappe.db.get_value("Loan Repayment", name, "docstatus") != 2]
		wrong += [d.loan for d in preflight.loan_differences(company, list(repaid)) if d.loan not in before]
		if wrong:
			frappe.throw(f"Lending did not take back the repayment completely ({', '.join(wrong)}). Nothing was changed.")
	return old["slips"]


def _check_repayments(repaid, end):
	"""Lending rebuilds later repayments in a separate job when an earlier one is cancelled."""
	for loan, name in repaid.items():
		access.require_loan("view_loans", loan)
		date = frappe.db.get_value("Loan Repayment", name, "value_date")
		later = frappe.db.get_value("Loan Repayment", {"against_loan": loan, "docstatus": 1, "name": ["!=", name], "value_date": [">=", date]})
		if later:
			frappe.throw(f"Loan {loan} has the later repayment {later}. Discard the later payroll first, or have the loan checked in Lending.")


def _not_excludable(name, slip, employee):
	if slip:
		if slip["status"] != "Draft":
			return f"{slip['employee_name']}: salary slip {slip['salary_slip']} is already submitted and cannot be excluded."
		if not slip["managed"]:
			return f"{slip['employee_name']}: salary slip {slip['salary_slip']} was not prepared here. Change it in Desk."
		return None
	if not employee:
		return f"{name} is not payable in this company and period."
	if employee["state"] == "Excluded":
		return f"{employee['employee_name']} is already excluded."
	return None


def reinclude(company, start_date, end_date, employee, snapshot=None):
	"""Undo an exclusion before the payroll is submitted. If drafts exist, the employee gets a freshly
	calculated one. Returns the new salary slip or None."""
	with _correcting("exclude", company, start_date, end_date, snapshot) as (start, end, state, people):
		row = people["exclusions"].get(employee)
		if not row or row.status != "Excluded" or any(r["employee"] == employee for r in state["rows"]):
			frappe.throw(f"{employee} is not excluded from this payroll.")
		if state["submitted_count"]:
			frappe.throw("Payroll of this period is already submitted. Use a supplementary payroll for this employee.")
		_require_payable(people, employee)
		slip = None
		if state["rows"] or row.payroll_entry:
			# The original run if it was made for this employee too, otherwise a run of its own.
			ours = frappe.db.exists("Payroll Employee Detail", {"parent": row.payroll_entry, "employee": employee}) if row.payroll_entry else None
			slip = _prepare(company, start, end, state, employee, people["snapshot"], ours and row.payroll_entry)
		exclusions.update(row.name, status="Re-included", reincluded_by=frappe.session.user, reincluded_on=now_datetime(), replacement_slip=slip)
	return slip


def recalculate(company, start_date, end_date, employee, snapshot=None):
	"""Calculate a draft again from the current records, or an employee whose calculation failed.
	An unchanged result keeps the existing slip. Returns (salary slip, changed)."""
	with _correcting("prepare", company, start_date, end_date, snapshot) as (start, end, state, people):
		slip = next((r for r in state["rows"] if r["employee"] == employee), None)
		if not slip and employee not in people["pending"]:
			frappe.throw(f"{employee} has no draft salary slip to calculate again.")
		if slip and (slip["status"] != "Draft" or not slip["managed"]):
			frappe.throw(f"Salary slip {slip['salary_slip']} is not a draft of this payroll.")
		_require_payable(people, employee)
		run = next((r for r in state["runs"] if slip and r["name"] == slip["payroll_entry"]), None)
		if (not run or run["run_type"] == "Supplementary") and not access.can("prepare_supplementary"):
			access.refuse("Only a Payroll Manager, HR Manager or System Manager can change a supplementary payroll.")
		if not slip and state["main_completed"]:
			frappe.throw("The main payroll is completed. Select this employee for a supplementary payroll.")
		name = _prepare(company, start, end, state, employee, people["snapshot"], run and run["name"], slip and slip["salary_slip"])
		row = people["exclusions"].get(employee)
		if row and slip and row.supplementary_slip == slip["salary_slip"] != name:
			exclusions.update(row.name, supplementary_slip=name)
	return name, not slip or name != slip["salary_slip"]


def calculate(company, start_date, end_date, employee):
	"""What a pending employee would be paid now. Saves nothing."""
	access.require_payroll("prepare_supplementary", company)
	start, end = drafts.checked_period(company, start_date, end_date)
	jobs.refuse_if_active(company)
	with payroll_lock(company), service():
		state, people = _review(company, start, end)
		_require_payable(people, employee)
		if any(r["employee"] == employee for r in state["rows"]):
			frappe.throw(f"{employee} already has a salary slip for this period.")
		return _calculated(_values(company, start, end, state), employee)


def _require_payable(people, employee):
	if not any(e["name"] == employee for e in people["eligible"]):
		other = next((e for e in people["excluded"] + people["not_applicable"] if e["name"] == employee), None)
		frappe.throw(f"{other['employee_name']} cannot be paid in this period: {other['reason']}." if other else f"{employee} is not payable in this company and period.")


def _values(company, start, end, state):
	return {
		"company": company, "start_date": start, "end_date": end, "cost_center": None,
		"st_run_type": "Supplementary" if state["rows"] else "Main", "st_original_entry": state["main_entry"],
	}


def _calculated(values, employee):
	calculated, failed = drafts.calculate(values, [employee])
	if failed:
		frappe.throw(f"{failed[0]['employee_name']} could not be calculated: {failed[0]['error']}")
	return calculated[employee]


def _prepare(company, start, end, state, employee, snapshot, entry=None, replaces=None):
	"""Calculate one slip, then store it in the given run or in a new one. Calculating rolls back, so
	nothing may be written before it, and the review is checked again after it."""
	if not replaces:
		drafts.refuse_beside_open_payroll(state)
	if entry:
		result = drafts.calculate_in(entry, employee, replaces)
	else:
		values = _values(company, start, end, state)
		result = _calculated(values, employee)
	_check(_review(company, start, end)[1], snapshot)
	if replaces:
		if not drafts.differences(frappe.get_doc("Salary Slip", replaces).as_dict(), result):
			return replaces
		_discard(replaces)
	if entry:
		return drafts.insert_slip(result, entry)
	new = drafts.store(values, {employee: result})
	return frappe.db.get_value("Salary Slip", {"payroll_entry": new.name, "employee": employee, "docstatus": 0})
