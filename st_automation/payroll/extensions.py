"""Controller extensions (hooks.extend_doctype_class). Outside `service()` they change nothing
for documents that were not created by the payroll service."""
from contextlib import contextmanager

import frappe
from frappe.utils import flt, get_first_day, getdate, nowdate


@contextmanager
def _flag(name, value):
	before = frappe.flags.get(name)
	frappe.flags[name] = value
	try:
		yield
	finally:
		frappe.flags[name] = before


def service():
	"""Marks the current request as the payroll service. Only payroll/drafts.py and payroll/corrections.py open it."""
	return _flag("st_payroll_service", True)


def in_service():
	return bool(frappe.flags.get("st_payroll_service"))


def loan_scope(loans):
	"""Let the payroll service raise demands and accruals for exactly these loans.

	The session user does not change and `ignore_permissions` is not used, so any other loan,
	document type or action is still checked normally.
	"""
	return _flag("st_loan_scope", frozenset(loans))


class ScopedLoanDocument:
	"""Loan Demand, Loan Interest Accrual and the two process documents that create them."""

	def _in_loan_scope(self, permtype):
		return permtype in ("create", "write", "submit") and self.get("loan") in (frappe.flags.get("st_loan_scope") or ())

	def has_permission(self, permtype="read", **kwargs):
		return self._in_loan_scope(permtype) or super().has_permission(permtype, **kwargs)

	def _check_transition_permission(self, permtype):
		if not self._in_loan_scope(permtype):
			super()._check_transition_permission(permtype)


class NoFuturePenalty(ScopedLoanDocument):
	"""Loan Demand and Loan Interest Accrual. For a month that is not over, Lending charges penalties
	up to the period end as if nothing would be paid before. Only days that have passed count: the
	penalty for an overdue day is due the day after, so a demand dated after today is not saved."""

	def _penalty_not_due(self):
		if not self._in_loan_scope("submit"):
			return False
		if self.doctype == "Loan Demand":
			return self.demand_type in ("Penalty", "Additional Interest") and getdate(self.demand_date) > getdate(nowdate())
		return self.interest_type == "Penal Interest" and getdate(self.posting_date) >= getdate(nowdate())

	def save(self, *args, **kwargs):
		return self if self._penalty_not_due() else super().save(*args, **kwargs)

	@frappe.whitelist()
	def submit(self):
		return self if self._penalty_not_due() else super().submit()


class LoanCompanyAccrual(ScopedLoanDocument):
	"""HRMS leaves the company empty, Frappe fills in the default company of the session user, and
	Lending then finds no loan and skips the interest. The deduction would depend on who drafts it."""

	def validate(self):
		if self._in_loan_scope("submit"):
			self.company = frappe.db.get_value("Loan", self.loan, "company")
		if hasattr(super(), "validate"):
			super().validate()


class ServiceReadableStructure:
	"""HRMS reads the Salary Structure as the session user. Payroll Manager and System Manager
	may prepare payroll but have no right on that document type."""

	def has_permission(self, permtype="read", **kwargs):
		return (permtype == "read" and in_service()) or super().has_permission(permtype, **kwargs)


class ServiceSalarySlip:
	"""HRMS sums earlier slips with the permissions of the session user. Someone who may prepare
	payroll but sees only their own slips would store a wrong year to date for everyone else."""

	def compute_year_to_date(self):
		if not in_service():
			return super().compute_year_to_date()
		start, end = self.get_year_to_date_period()
		net, gross = self._submitted_before(start, end)
		self.year_to_date = net + self.net_pay
		self.gross_year_to_date = gross + self.gross_pay

	def compute_month_to_date(self):
		if not in_service():
			return super().compute_month_to_date()
		self.month_to_date = self._submitted_before(get_first_day(self.start_date), self.start_date)[0] + self.net_pay

	def _submitted_before(self, start, end):
		return [flt(v) for v in frappe.db.sql(
			"""select sum(net_pay), sum(gross_pay) from `tabSalary Slip`
			where employee = %s and start_date >= %s and end_date < %s and name != %s and docstatus = 1""",
			(self.employee, start, end, self.name),
		)[0]]


class ManagedPayrollEntry:
	"""Replaces HRMS slip creation for entries of the payroll service. HRMS raises loan demands
	while drafting and rolls the whole request back when one slip fails."""

	@frappe.whitelist(methods=["POST"])
	def create_salary_slips(self) -> None:
		if not self.get("st_managed"):
			return super().create_salary_slips()
		self._service_only()
		from st_automation.payroll.drafts import insert_slips

		insert_slips(self)

	@frappe.whitelist(methods=["POST"])
	def submit_salary_slips(self) -> None:
		if self.get("st_managed"):
			self._service_only()
		return super().submit_salary_slips()

	def get_linked_salary_slips(self):
		"""HRMS cancels and deletes these when a run is cancelled. Slips discarded by an exclusion or a
		recalculation are audit records and stay."""
		slips = super().get_linked_salary_slips()
		return [s for s in slips if s.docstatus != 2] if self.get("st_managed") else slips

	def _service_only(self):
		if not in_service():
			from st_automation.payroll.guards import refuse_managed

			refuse_managed(self.name)
