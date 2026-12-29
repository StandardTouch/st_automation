"""Synthetic company, employees, salaries and loans for the payroll integration tests.

`reset` deletes payroll, loan and employee rows with SQL. It only ever touches COMPANY, and
the tests refuse to start unless site_config has `st_payroll_disposable_site`.
"""
import datetime
import unittest
from contextlib import contextmanager
from unittest import mock

import frappe
from frappe.utils import add_days, add_months, get_first_day, get_last_day, getdate, nowdate

from st_automation.api import payroll as api

COMPANY, ABBR = "ST Payroll Test", "STPT"
OTHER, OTHER_ABBR = "ST Payroll Other", "STPO"
STRUCTURE, PRODUCT = "STPT Monthly", "STPT-LOAN"
ROLE_USERS = {
	"hr_user": "HR User", "payroll": "Payroll Manager", "hr": "HR Manager",
	"accounts": "Accounts Manager", "system": "System Manager", "nobody": "Employee",
}


@contextmanager
def today_is(date):
	"""Move the clock of this process."""
	noon = datetime.datetime.combine(getdate(date), datetime.time(12))
	with mock.patch("frappe.utils.data.now_datetime", lambda: noon):
		yield


def month(offset=0):
	first = get_first_day(add_months(nowdate(), offset))
	return str(first), str(get_last_day(first))


def _once(doctype, filters, **values):
	name = frappe.db.exists(doctype, filters)
	if name:
		return name
	doc = frappe.get_doc({"doctype": doctype, **values})
	doc.insert(ignore_permissions=True)
	if doc.meta.is_submittable:
		doc.submit()
	return doc.name


def account(company, abbr, title, parent, root_type, account_type=""):
	return _once("Account", f"{title} - {abbr}", account_name=title, company=company, root_type=root_type,
		account_type=account_type, account_currency="INR",
		parent_account=frappe.db.get_value("Account", {"company": company, "is_group": 1, "account_name": parent}))


def setup_site():
	frappe.set_user("Administrator")
	for year in {getdate(month(o)[0]).year - (getdate(month(o)[0]).month < 4) for o in (-12, 0, 6)}:
		if not frappe.db.sql("select name from `tabFiscal Year` where year_start_date <= %s and year_end_date >= %s", (f"{year}-06-01", f"{year}-06-01")):
			_once("Fiscal Year", f"{year}-{year + 1}", year=f"{year}-{year + 1}", year_start_date=f"{year}-04-01", year_end_date=f"{year + 1}-03-31")
	holidays = _once("Holiday List", "STPT Holidays", holiday_list_name="STPT Holidays", from_date="2024-01-01", to_date="2030-12-31")
	order = frappe.db.get_value("Loan Demand Offset Order", {"title": "STPT Order"}) or _once(
		"Loan Demand Offset Order", {"title": "STPT Order"}, title="STPT Order",
		components=[{"demand_type": t} for t in ("EMI (Principal + Interest)", "Penalty", "Charges")])
	set_offset_order(order)
	for company, abbr in ((COMPANY, ABBR), (OTHER, OTHER_ABBR)):
		_once("Company", company, company_name=company, abbr=abbr, default_currency="INR", country="India", chart_of_accounts="Standard")
		payable = account(company, abbr, "STPT Payroll Payable", "Current Liabilities", "Liability", "Payable")
		frappe.db.set_value("Company", company, {
			"default_holiday_list": holidays, "default_payroll_payable_account": payable, "enable_loan_accounting": 1,
			"loan_accrual_frequency": "Monthly", "collection_offset_sequence_for_standard_asset": order,
			"collection_offset_sequence_for_sub_standard_asset": order,
		})
		_once("Holiday List Assignment", {"assigned_to": company, "docstatus": 1}, applicable_for="Company", assigned_to=company,
			holiday_list=holidays, from_date="2024-01-01")
	expense = account(COMPANY, ABBR, "STPT Salary", "Indirect Expenses", "Expense", "Expense Account")
	other_expense = account(OTHER, OTHER_ABBR, "STPT Salary", "Indirect Expenses", "Expense", "Expense Account")
	accounts = [{"company": COMPANY, "account": expense}, {"company": OTHER, "account": other_expense}]
	for name, abbr, kind in (("STPT Basic", "STB", "Earning"), ("STPT Bonus", "STBO", "Earning"), ("STPT Fine", "STF", "Deduction"), ("STPT PF", "STPF", "Deduction")):
		_once("Salary Component", name, salary_component=name, salary_component_abbr=abbr, type=kind, accounts=accounts, depends_on_payment_days=int(name == "STPT Basic"))
	for company, name in ((COMPANY, STRUCTURE), (OTHER, "STPO Monthly")):
		if not frappe.db.exists("Salary Structure", name):
			s = frappe.get_doc({
				"doctype": "Salary Structure", "__newname": name, "company": company, "currency": "INR", "is_active": "Yes",
				"payroll_frequency": "Monthly",
				"earnings": [{"salary_component": "STPT Basic", "abbr": "STB", "amount_based_on_formula": 1, "formula": "base", "depends_on_payment_days": 1}],
				"deductions": [{"salary_component": "STPT PF", "abbr": "STPF", "amount_based_on_formula": 1, "formula": "STB * 0.01"}],
			})
			s.insert()
			s.submit()
	_loan_product(order)
	# Native HRMS skips loan interest when the default company of the user is another one.
	frappe.defaults.set_user_default("company", COMPANY, "Administrator")
	frappe.db.set_single_value("Payroll Settings", "email_salary_slip_to_employee", 0)
	for user in ROLE_USERS:
		_once("User", f"stpt_{user}@example.com", email=f"stpt_{user}@example.com", first_name=f"STPT {user}", send_welcome_email=0)
	restore_access()
	frappe.db.commit()


def set_offset_order(order, *types):
	doc = frappe.get_doc("Loan Demand Offset Order", order)
	doc.set("components", [{"demand_type": t} for t in types or ("EMI (Principal + Interest)", "Penalty", "Additional Interest", "Charges")])
	doc.save()
	frappe.db.commit()
	frappe.clear_cache()


def set_roles(user, *roles):
	doc = frappe.get_doc("User", f"stpt_{user}@example.com")
	doc.enabled = 1
	doc.set("roles", [{"role": r} for r in roles])
	doc.save()
	frappe.db.commit()
	frappe.clear_cache()


def restore_access():
	"""Undo what a test changed, also when it was interrupted."""
	frappe.set_user("Administrator")
	for user, role in ROLE_USERS.items():
		set_roles(user, role)
	frappe.db.delete("Custom DocPerm", {"parent": "Loan", "role": "HR Manager"})
	frappe.db.set_single_value("System Settings", "apply_strict_user_permissions", 0)
	frappe.db.commit()
	frappe.clear_cache()


def _loan_product(order):
	asset, income, cost, liability = ("Current Assets", "Asset"), ("Indirect Income", "Income"), ("Indirect Expenses", "Expense"), ("Current Liabilities", "Liability")
	fields = {
		"loan_account": (asset, ""), "interest_income_account": (income, "Income Account"), "penalty_income_account": (income, "Income Account"),
		"interest_accrued_account": (asset, ""), "interest_receivable_account": (asset, "Receivable"), "penalty_accrued_account": (asset, ""),
		"penalty_receivable_account": (asset, "Receivable"), "broken_period_interest_recovery_account": (income, "Income Account"),
		"additional_interest_income": (income, "Income Account"), "additional_interest_accrued": (asset, ""),
		"additional_interest_receivable": (asset, "Receivable"), "write_off_account": (cost, ""), "interest_waiver_account": (cost, ""),
		"security_deposit_account": (liability, ""), "customer_refund_account": (liability, ""),
		"write_off_recovery_account": (income, "Income Account"), "penalty_waiver_account": (cost, ""),
	}
	accounts = {f: account(COMPANY, ABBR, f"STPT {f}"[:60], parent, root, kind) for f, ((parent, root), kind) in fields.items()}
	bank = account(COMPANY, ABBR, "STPT Bank", "Bank Accounts", "Asset", "Bank")
	_once("Loan Product", PRODUCT, product_code=PRODUCT, product_name=PRODUCT, company=COMPANY, is_term_loan=1,
		maximum_loan_amount=90000000, rate_of_interest=12, penalty_interest_rate=24, repayment_schedule_type="Monthly as per repayment start date",
		min_auto_closure_tolerance_amount=-1, max_auto_closure_tolerance_amount=1, emi_rounding_method="Round to Nearest",
		collection_offset_sequence_for_standard_asset=order, collection_offset_sequence_for_sub_standard_asset=order,
		disbursement_account=bank, payment_account=bank, **accounts)


def reset():
	"""Empty the test companies. SQL on purpose: guards must not be needed to clean up."""
	frappe.set_user("Administrator")
	frappe.db.rollback()
	companies = (COMPANY, OTHER)
	child_of = lambda parent: [d for d in frappe.get_all("DocField", {"parent": parent, "fieldtype": ["like", "Table%"]}, pluck="options")]  # noqa: E731
	for doctype in ("Payroll Submission", "Salary Slip", "Payroll Entry", "Journal Entry", "Salary Structure Assignment", "Loan Repayment Schedule", "Loan"):
		for child in set(child_of(doctype)):
			frappe.db.sql(f"delete c from `tab{child}` c join `tab{doctype}` p on p.name = c.parent where p.company in %s", (companies,))
	for doctype in (
		"Payroll Submission", "Payroll Exclusion", "Salary Slip", "Payroll Entry", "Journal Entry", "GL Entry", "Payment Ledger Entry", "Additional Salary", "Salary Structure Assignment",
		"Loan Demand", "Loan Interest Accrual", "Loan Repayment", "Loan Disbursement", "Loan Repayment Schedule",
		"Process Loan Demand", "Process Loan Interest Accrual", "Loan", "Employee",
	):
		if frappe.db.has_column(doctype, "company"):
			frappe.db.sql(f"delete from `tab{doctype}` where company in %s", (companies,))
	frappe.db.delete("User Permission", {"user": ["like", "stpt_%"]})
	frappe.db.set_value("Salary Structure", STRUCTURE, "is_active", "Yes")
	frappe.db.commit()
	frappe.clear_cache()


def employee(title, base=50000, company=COMPANY, structure=None, assign_from=None, **values):
	doc = frappe.get_doc({
		"doctype": "Employee", "first_name": title, "company": company, "gender": frappe.db.get_value("Gender", {}, "name"),
		"date_of_birth": "1990-01-01", "date_of_joining": month(-8)[0], "status": "Active", "holiday_list": "STPT Holidays", **values,
	}).insert()
	if base:
		assign(doc.name, base, company, structure, assign_from or doc.date_of_joining)
	return doc.name


def assign(name, base, company=COMPANY, structure=None, from_date=None):
	a = frappe.get_doc({
		"doctype": "Salary Structure Assignment", "employee": name, "company": company, "base": base, "currency": "INR",
		"salary_structure": structure or (STRUCTURE if company == COMPANY else "STPO Monthly"), "from_date": from_date or month(-8)[0],
	}).insert()
	a.submit()
	return a.name


def loan(applicant, amount=120000, periods=12, first_due=None, posted=True, sanctioned=None, rate=12):
	"""Disbursed a month before the first instalment, by default last month. `posted` simulates
	the daily scheduler up to today; without it Lending has not raised any demand yet."""
	paid_out = str(add_months(first_due, -1)) if first_due else month(-1)[0]
	first_due = first_due or month(-1)[1]
	doc = frappe.get_doc({
		"doctype": "Loan", "applicant_type": "Employee", "applicant": applicant, "company": COMPANY, "loan_product": PRODUCT,
		"loan_amount": sanctioned or amount, "repayment_method": "Repay Over Number of Periods", "repayment_periods": periods,
		"repayment_start_date": first_due, "posting_date": paid_out, "rate_of_interest": rate, "repay_from_salary": 1,
	}).insert()
	doc.submit()
	disburse(doc.name, amount, paid_out, first_due)
	if posted:
		post_loan(doc.name)
	return doc.name


def disburse(loan, amount, date, first_due):
	frappe.get_doc({
		"doctype": "Loan Disbursement", "against_loan": loan, "disbursement_date": date, "posting_date": date,
		"repayment_start_date": first_due, "company": COMPANY, "disbursed_amount": amount,
	}).insert().submit()
	frappe.db.commit()


def post_loan(name):
	"""What the daily jobs of Lending do up to today. The interest job posts for yesterday."""
	from lending.loan_management.doctype.process_loan_demand.process_loan_demand import process_daily_loan_demands
	from lending.loan_management.doctype.process_loan_interest_accrual.process_loan_interest_accrual import process_loan_interest_accrual_for_loans

	# Instalments first: penalties for passed days need them.
	process_daily_loan_demands(nowdate(), PRODUCT, name)
	process_loan_interest_accrual_for_loans(add_days(nowdate(), -1), PRODUCT, name, company=COMPANY)
	frappe.db.commit()


def complete(entry):
	"""Submit a run officially, as the session user."""
	seen = api.get_payroll_confirmation(entry)
	assert seen["status"] == "success", seen["message"]
	assert seen["data"]["can_submit"], (seen["data"]["blockers"], seen["data"]["changes"])
	done = api.submit_payroll(entry, seen["data"]["snapshot"], 1)
	assert done["status"] == "success", done["message"]
	return done["data"]["submission"]


def fingerprint():
	"""Row count and content checksum of every table a payroll draft must not touch."""
	out = {}
	for doctype in (
		"Loan", "Loan Demand", "Loan Interest Accrual", "Loan Repayment", "Loan Repayment Schedule", "Repayment Schedule",
		"Loan Disbursement", "Process Loan Demand", "Process Loan Interest Accrual", "GL Entry", "Journal Entry",
		"Payment Ledger Entry", "Additional Salary", "Company", "DocShare", "Email Queue",
	):
		columns = ", ".join(f"`{c}`" for c in frappe.db.get_table_columns(doctype))
		out[doctype] = frappe.db.sql(f"select count(*), sum(crc32(concat_ws('|', {columns}))) from `tab{doctype}`")[0]
	return out


def set_up_module():
	if not getattr(frappe.local, "db", None) or not frappe.conf.get("st_payroll_disposable_site"):
		raise unittest.SkipTest("needs a disposable site")
	setup_site()


@contextmanager
def as_user(key):
	frappe.set_user(f"stpt_{key}@example.com")
	try:
		yield
	finally:
		frappe.set_user("Administrator")


class PayrollCase(unittest.TestCase):
	def setUp(self):
		reset()
		self.period = month(0)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def preview(self, period=None, company=None):
		r = api.get_payroll_eligibility(company or COMPANY, *(period or self.period))
		self.assertEqual(r["status"], "success", r["message"])
		return r["data"]

	def generate(self, period=None, company=None, ok=True, **over):
		p = self.preview(period, company)
		r = api.run_payroll_and_report(company or COMPANY, *(period or self.period), **{
			"eligibility_snapshot": p["snapshot"], "acknowledged_excluded": [e["name"] for e in p["excluded"]], **over})
		self.assertEqual(r["status"], "success" if ok else "error", r["message"])
		return r["data"] if ok else r["message"]

	def native_slip(self, employee, period=None, **values):
		start, end = period or self.period
		return frappe.get_doc({"doctype": "Salary Slip", "employee": employee, "company": COMPANY, "start_date": start, "end_date": end,
			"posting_date": end, "payroll_frequency": "Monthly", "currency": "INR", "exchange_rate": 1, **values})

	def legacy_entry(self, employees, period=None):
		"""A Payroll Entry as the former code left it: draft, with slips linked by hand."""
		start, end = period or self.period
		entry = frappe.get_doc({"doctype": "Payroll Entry", "company": COMPANY, "start_date": start, "end_date": end, "posting_date": end,
			"payroll_frequency": "Monthly", "currency": "INR", "exchange_rate": 1, "cost_center": frappe.db.get_value("Company", COMPANY, "cost_center"),
			"payroll_payable_account": frappe.db.get_value("Company", COMPANY, "default_payroll_payable_account"),
			"employees": [{"employee": e} for e in employees]}).insert()
		slips = [self.native_slip(e, period, payroll_entry=entry.name).insert() for e in employees]
		frappe.db.commit()
		return entry, slips

	def allow(self, user, linked, value, applicable_for=None):
		frappe.get_doc({"doctype": "User Permission", "user": f"stpt_{user}@example.com", "allow": linked, "for_value": value,
			"apply_to_all_doctypes": int(not applicable_for), "applicable_for": applicable_for}).insert()
		frappe.db.commit()
