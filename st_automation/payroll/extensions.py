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
	"""Marks the current request as the payroll service. Only the modules of this package open it."""
	return _flag("st_payroll_service", True)


def in_service():
	return bool(frappe.flags.get("st_payroll_service"))


def without_native_email():
	"""HRMS emails a slip while it is being submitted, unless it knows that a Payroll Entry does it."""
	return _flag("via_payroll_entry", True)


def loan_scope(loans):
	"""Let the payroll service raise demands and accruals, and book repayments, for exactly these loans.

	The session user does not change and `ignore_permissions` is not used, so any other loan,
	document type or action is still checked normally.
	"""
	return _flag("st_loan_scope", frozenset(loans))


def share_loan(name, **rights):
	"""Give the session user access to one loan inside the open transaction. The caller deletes the
	returned DocShare before the commit, so nobody else ever sees it."""
	share = frappe.get_doc({"doctype": "DocShare", "user": frappe.session.user, "share_doctype": "Loan", "share_name": name, "read": 1, **rights})
	share.name = frappe.generate_hash(length=10)
	share.db_insert()
	return share.name


class ScopedLoanDocument:
	"""Loan Demand, Loan Interest Accrual and the two process documents that create them."""

	_loan_field = "loan"
	_loan_rights = ("create", "write", "submit")

	def _in_loan_scope(self, permtype):
		return permtype in self._loan_rights and self.get(self._loan_field) in (frappe.flags.get("st_loan_scope") or ())

	def has_permission(self, permtype="read", **kwargs):
		return self._in_loan_scope(permtype) or super().has_permission(permtype, **kwargs)

	def _check_transition_permission(self, permtype):
		if not self._in_loan_scope(permtype):
			super()._check_transition_permission(permtype)


class ScopedLoanRepayment(ScopedLoanDocument):
	"""HRMS books the repayment as the user who submits the salary slip."""

	_loan_field = "against_loan"
	_loan_rights = (*ScopedLoanDocument._loan_rights, "cancel")  # with the slip, see corrections.discard_old_payroll


class ClassifiedAfterPayroll(ScopedLoanDocument):
	"""Process Loan Classification. Lending updates the overdue days of a repaid loan in a job after the
	commit, as the user who submitted. That user may do it only for a loan their payroll just repaid."""

	def _in_loan_scope(self, permtype):
		return super()._in_loan_scope(permtype) or (permtype in self._loan_rights and self._repaid_by_payroll())

	def on_submit(self):
		if frappe.has_permission("Loan", "write", self.loan) or not self._in_loan_scope("submit"):
			return super().on_submit()
		share = share_loan(self.loan, write=1)  # Lending asks for write permission on the loan it classifies
		try:
			super().on_submit()
		finally:
			frappe.db.delete("DocShare", {"name": share})

	def _repaid_by_payroll(self):
		# Only the job of Lending itself: never a request of a client, and none of the options it does not use.
		if getattr(frappe.local, "request", None) or self.force_update_dpd_in_loan or self.is_backdated:
			return False
		return bool(self.loan and frappe.db.sql(
			"""select 1 from `tabLoan Repayment` r join `tabSalary Slip Loan` l on l.loan_repayment_entry = r.name
			where r.against_loan = %s and r.docstatus = 1 and r.owner = %s and date(r.value_date) = %s limit 1""",
			(self.loan, frappe.session.user, getdate(self.posting_date)),
		))


class NoFuturePenalty(ScopedLoanDocument):
	"""Loan Demand and Loan Interest Accrual. For a month that is not over, Lending charges penalties
	up to the period end as if nothing would be paid before. Only days that have passed count: the
	penalty for an overdue day is due the day after, so a demand dated after today is not saved."""

	# A repayment takes back what was raised for days after it, for example when it closes the loan.
	_loan_rights = (*ScopedLoanDocument._loan_rights, "cancel")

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

	def get_sal_slip_list(self, ss_status, *args, **kwargs):
		"""The accounting preview reads the drafts as if they were submitted. It is always rolled back."""
		if ss_status == 1 and self.flags.st_preview:
			ss_status = 0
		return super().get_sal_slip_list(ss_status, *args, **kwargs)

	def make_journal_entry(self, *args, **kwargs):
		"""ERPNext puts a Journal Entry with more than 100 rows in a queue instead of submitting it. In the
		payroll service it belongs to the same transaction as the salary slips, so only the queue is skipped."""
		if not (self.get("st_managed") and in_service() and kwargs.get("submit_journal_entry")):
			return super().make_journal_entry(*args, **kwargs)
		slips = kwargs.pop("submitted_salary_slips", None)
		journal = super().make_journal_entry(*args, **{**kwargs, "submit_journal_entry": False})
		journal._submit()
		if slips:
			self.set_journal_entry_in_salary_slips(slips, jv_name=journal.name)
		self.flags.st_journals = [*(self.flags.st_journals or []), journal.name]
		return journal

	def get_linked_salary_slips(self):
		"""HRMS cancels and deletes these when a run is cancelled. Slips discarded by the payroll service
		are audit records and stay."""
		slips = super().get_linked_salary_slips()
		return [s for s in slips if s.docstatus != 2] if self.get("st_managed") or in_service() else slips

	def _service_only(self):
		if not in_service():
			from st_automation.payroll.guards import refuse_managed

			refuse_managed(self.name)
