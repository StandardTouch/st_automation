"""Draft payroll without side effects on loans.

HRMS raises loan demands, interest and ledger entries as soon as it drafts a slip, for every
instalment up to the period end, and after it has calculated the deduction. Drafting a month
that is not over therefore changes loans, and drafting twice gives a different net pay.

Here HRMS does the full calculation inside a savepoint that is always rolled back. The draft
is then inserted with the calculated rows, for which HRMS skips the demand step. The loan
deduction for the whole period is kept in `st_projected_loan` for review.
"""
from contextlib import contextmanager

import frappe
from frappe.model import no_value_fields
from frappe.utils import flt, getdate, strip_html

from st_automation.payroll import access, eligibility, reconcile
from st_automation.payroll.extensions import loan_scope, service
from st_automation.payroll.lock import payroll_lock

_ROW_TABLES = ("earnings", "deductions", "employer_contributions")


def generate(company, start_date, end_date, snapshot, acknowledged_excluded=None, cost_center=None):
	"""Create draft slips for every eligible employee who has none. One transaction, one commit."""
	access.require("prepare", company)
	start, end = _checked_period(company, start_date, end_date)

	with payroll_lock(company):
		before = reconcile.period_state(company, start, end)
		people = eligibility.evaluate(company, start, end, before["rows"])
		problem = eligibility.confirmation_error(people, people["snapshot"], snapshot, acknowledged_excluded)
		if problem:
			frappe.throw(problem)
		if not people["pending"]:
			return {"payroll_entry": None, "created": 0, "failed": [], "run_type": None}

		# Any further run beside live salary slips is supplementary.
		main = next((r["name"] for r in before["runs"] if r["total_processed"]), None)
		run_type = "Supplementary" if before["rows"] else "Main"
		if run_type == "Supplementary" and not access.can("prepare_supplementary"):
			frappe.throw(
				"Salary slips already exist for this period. Only a Payroll Manager, HR Manager or "
				"System Manager can prepare a supplementary payroll.",
				frappe.PermissionError,
			)
		values = {
			"company": company, "start_date": start, "end_date": end,
			"cost_center": cost_center, "st_run_type": run_type, "st_original_entry": main,
		}
		with service():
			calculated, failed = _calculate(values, people["pending"])
			if not calculated:
				frappe.throw(f"No salary slip could be calculated. {failed[0]['employee_name']}: {failed[0]['error']}")
			for f in failed:
				frappe.log_error(title="Payroll draft not created", message=f"{f['employee']}: {f['error']}")
			entry = _new_entry(values, list(calculated))
			entry.flags.st_calculated = calculated
			entry.insert(ignore_permissions=True)
			entry.submit()
		frappe.db.commit()
		return {"payroll_entry": entry.name, "created": len(calculated), "failed": failed, "run_type": run_type}


def insert_slips(entry):
	"""Called by the Payroll Entry while it is being submitted (see ManagedPayrollEntry)."""
	for employee, result in entry.flags.st_calculated.items():
		slip = _new_slip(entry, employee)
		slip.update(result)
		slip.insert(ignore_permissions=True)
	entry.db_set({"salary_slips_created": 1, "status": "Submitted", "error_message": ""})


def _checked_period(company, start_date, end_date):
	from erpnext.accounts.utils import get_fiscal_year

	start, end = getdate(start_date), getdate(end_date)
	if end < start:
		frappe.throw("End date cannot be before the start date.")
	blocked = reconcile.draft_block(start)
	if blocked:
		frappe.throw(blocked)
	for day in (start, end):
		if not get_fiscal_year(day, company=company, raise_on_missing=False):
			frappe.throw(f"No active Fiscal Year covers {day} for {company}. Create or extend the Fiscal Year, then run payroll again.")
	if not frappe.db.get_value("Company", company, "default_payroll_payable_account"):
		frappe.throw(f"Set the Default Payroll Payable Account of {company} in the Company master, then run payroll again.")
	return start, end


def _calculate(values, employees):
	"""Let HRMS calculate every slip, loans included, and undo all of it."""
	calculated, failed = {}, []
	with _undone("st_payroll_entry"):
		entry = _new_entry(values, employees)
		entry.insert(ignore_permissions=True)
		for employee in employees:
			try:
				with _undone("st_payroll_slip"):
					calculated[employee] = _calculate_slip(entry, employee)
			except Exception as e:
				frappe.clear_messages()
				failed.append({
					"employee": employee,
					"employee_name": frappe.db.get_value("Employee", employee, "employee_name"),
					"error": strip_html(str(e) or type(e).__name__)[:200],
				})
	return calculated, failed


def _calculate_slip(entry, employee):
	loans = frappe.get_all("Loan", {
		"applicant_type": "Employee", "applicant": employee, "company": entry.company,
		"docstatus": 1, "repay_from_salary": 1, "status": ("!=", "Closed"),
	}, pluck="name") if frappe.db.exists("DocType", "Loan") else []
	slip = _new_slip(entry, employee)
	with loan_scope(loans):
		slip.insert(ignore_permissions=True)
		if loans:
			# The first pass read the loans before it raised the demands: read them again.
			slip.set("loans", [])
			slip.save(ignore_permissions=True)
	# HRMS also copies every field a structure and a slip have in common, such as mode of payment.
	shared = [f.fieldname for f in frappe.get_meta("Salary Structure").fields
		if f.fieldtype not in no_value_fields and slip.meta.has_field(f.fieldname)]
	return {
		**{f: slip.get(f) for f in shared},
		"salary_structure": slip.salary_structure,
		"st_projected_loan": flt(slip.get("total_loan_repayment")),
		**{t: [r.as_dict(no_default_fields=True) for r in slip.get(t) or []] for t in _ROW_TABLES},
	}


@contextmanager
def _undone(name):
	"""Undo everything in the block, including what it queued for after the commit."""
	queues = (frappe.db.before_commit, frappe.db.after_commit)
	lengths = [len(q) for q in queues]
	on_rollback = len(frappe.db.after_rollback)
	frappe.db.savepoint(name)
	try:
		yield
	finally:
		frappe.db.rollback(save_point=name)
		for queue, length in zip(queues, lengths):
			queue.cut(length)
		# Frappe runs these only for a full rollback. They drop cached copies of undone documents.
		for callback in frappe.db.after_rollback.cut(on_rollback):
			callback()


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
