"""Proof that a submission did what was approved. Runs inside its transaction, before the commit, and
reads everything back from the tables. Whatever does not match undoes the whole submission."""
import frappe
from frappe.utils import cint, flt, getdate

from st_automation.payroll import preflight

_CENT = 0.01


def _differ(a, b, rows=1):
	return abs(flt(a) - flt(b)) > _CENT * rows / 2 + 1e-6


def verify(entry, slips, journals, principal_before):
	"""`slips`: preflight rows as approved. Returns [(document type, name, purpose, slip row, loan, amount)]."""
	names = [s.name for s in slips]
	stored = {r.name: r for r in frappe.db.sql(
		"""select s.name, s.employee, s.docstatus, s.status, s.net_pay, s.gross_pay, s.journal_entry, j.docstatus as journal_docstatus from `tabSalary Slip` s
		left join `tabJournal Entry` j on j.name = s.journal_entry where s.payroll_entry = %s and s.docstatus < 2""", entry.name, as_dict=True)}
	if set(stored) != set(names):
		_fail("the salary slips of the run are not the approved ones")
	for s in slips:
		row = stored[s.name]
		if row.docstatus != 1 or row.employee != s.employee or _differ(row.net_pay, s.net_pay) or _differ(row.gross_pay, s.gross_pay):
			_fail(f"salary slip {s.name} was not submitted as approved")
		if flt(s.gross_pay) and (row.journal_docstatus != 1 or row.journal_entry not in journals):
			_fail(f"salary slip {s.name} has no submitted salary accrual")
	documents = [("Salary Slip", s.name, "Salary slip", s, None, s.net_pay) for s in slips]
	repayments = _repayments(entry, slips, principal_before)
	documents += _journals(entry, journals, {r.journal_entry for r in stored.values()})
	documents += repayments
	_payable(entry, slips, {r.journal_entry for r in stored.values() if r.journal_entry}, [d[1] for d in repayments])
	return documents


def _fail(what):
	frappe.throw(f"The final check found a problem: {what}. The submission was undone.", title="Payroll Verification")


def _repayments(entry, slips, principal_before):
	out, paid = [], {}
	if not any(s.loans for s in slips):
		return out
	rows = {r.row: r for r in frappe.db.sql(
		"""select l.name as `row`, r.name, r.docstatus, r.against_loan, r.applicant, r.company, r.amount_paid, r.principal_amount_paid, r.total_interest_paid, r.payroll_payable_account,
			(select count(*) from `tabSalary Slip Loan` o where o.loan_repayment_entry = r.name) as used
		from `tabSalary Slip Loan` l join `tabLoan Repayment` r on r.name = l.loan_repayment_entry
		where l.parenttype = 'Salary Slip' and l.parent in %s""", ([s.name for s in slips],), as_dict=True)}
	for s in slips:
		for d in s.loans:
			r = rows.get(d.name)
			if not r or r.docstatus != 1:
				_fail(f"salary slip {s.name} deducts loan {d.loan}, but the loan repayment is missing")
			if r.used != 1 or (r.against_loan, r.applicant, r.company, r.payroll_payable_account) != (d.loan, s.employee, entry.company, entry.payroll_payable_account):
				_fail(f"loan repayment {r.name} does not belong to salary slip {s.name}")
			# The last instalment may be off by the closing tolerance of the loan product.
			closed = frappe.db.get_value("Loan", d.loan, "status") == "Closed"
			if _differ(r.amount_paid, d.total_payment) or (not closed and (_differ(r.principal_amount_paid, d.principal_amount) or _differ(r.total_interest_paid, d.interest_amount))):
				_fail(f"loan repayment {r.name} books other amounts than salary slip {s.name}")
			paid[d.loan] = paid.get(d.loan, 0) + flt(r.principal_amount_paid)
			out.append(("Loan Repayment", r.name, "Loan repayment", s, d.loan, r.amount_paid))
	for loan, principal in paid.items():
		if _differ(frappe.db.get_value("Loan", loan, "total_principal_paid"), flt(principal_before.get(loan)) + principal):
			_fail(f"the outstanding principal of loan {loan} did not go down by the repayment")
	for d in preflight.loan_differences(entry.company, list(paid)) if preflight.loan_accounting(entry.company) else ():
		_fail(f"the ledger shows {d.ledger:,.2f} of {d.kind} for loan {d.loan} in {d.account}, but Lending shows {d.lending:,.2f}")
	wrong = frappe.db.sql(
		"""select d.name from `tabLoan Repayment Detail` p join `tabLoan Demand` d on d.name = p.loan_demand join `tabLoan Repayment` r on r.name = p.parent
		where p.parent in %s and (d.docstatus != 1 or d.loan != r.against_loan or date(d.demand_date) > %s or d.outstanding_amount < %s) limit 1""",
		([x[1] for x in out], getdate(entry.end_date), -_CENT))
	if wrong:
		_fail(f"loan demand {wrong[0][0]} is not a demand this payroll may repay")
	return out


def _journals(entry, journals, accruals):
	out = []
	for name in journals:
		j = frappe.db.get_value("Journal Entry", name, ["docstatus", "company", "posting_date", "total_debit", "total_credit"], as_dict=True)
		if not j or j.docstatus != 1 or j.company != entry.company or getdate(j.posting_date) != getdate(entry.posting_date):
			_fail(f"journal entry {name} is not submitted for {entry.company} on {entry.posting_date}")
		booked = _net("select account, sum(debit) - sum(credit) from `tabGL Entry` where voucher_type = 'Journal Entry' and voucher_no = %s and is_cancelled = 0 group by account", name)
		lines = _net("select account, sum(debit) - sum(credit) from `tabJournal Entry Account` where parent = %s group by account", name)
		if not booked or _differ(j.total_debit, j.total_credit) or _differ(sum(booked.values()), 0) or any(_differ(booked.get(a), v) for a, v in lines.items()):
			_fail(f"journal entry {name} is not completely in the ledger")
		out.append(("Journal Entry", name, "Salary accrual" if name in accruals else "Employer contribution", None, None, j.total_debit))
	return out


def _net(query, name):
	return {account: flt(value) for account, value in frappe.db.sql(query, name)}


def _payable(entry, slips, accruals, repayments):
	"""What the run leaves in payroll payable must be what the native salary payment will pay out."""
	account = entry.payroll_payable_account
	left = rows = 0
	if accruals:
		left, rows = frappe.db.sql(
			"""select sum(if(account = %(account)s and reference_type = 'Payroll Entry' and reference_name = %(entry)s, credit - debit, 0)), count(*)
			from `tabJournal Entry Account` where parent in %(journals)s""", {"journals": list(accruals), "account": account, "entry": entry.name})[0]
	if repayments:
		left = flt(left) - flt(frappe.db.sql(
			"select sum(debit) - sum(credit) from `tabGL Entry` where voucher_type = 'Loan Repayment' and voucher_no in %s and account = %s and is_cancelled = 0", (repayments, account))[0][0])
	expected = -sum(flt(d.total_payment) for s in slips for d in s.loans)
	for s in slips:
		for d in s.components:
			if d.parentfield in ("earnings", "deductions") and not (d.do_not_include_in_total and d.do_not_include_in_accounts) \
					and not frappe.get_cached_value("Salary Component", d.salary_component, "statistical_component"):
				expected += flt(d.amount) * (1 if d.parentfield == "earnings" else -1)
	# HRMS rounds each line, one for each account and cost center, and derives the payable from them.
	if _differ(left, expected, max(cint(rows), 1) + 1):
		_fail(f"{account} is credited with {flt(left, 2):,.2f}, but {flt(expected, 2):,.2f} is payable to the employees. {flt(flt(left) - expected, 2):,.2f} is unexplained")
