"""Synthetic company, employees, salaries and loans for the payroll integration tests.

`reset` deletes payroll, loan and employee rows with SQL. It only ever touches COMPANY, and
the tests refuse to start unless site_config has `st_payroll_disposable_site`.
"""
import frappe
from frappe.utils import add_months, get_first_day, get_last_day, getdate, nowdate

COMPANY, ABBR = "ST Payroll Test", "STPT"
OTHER, OTHER_ABBR = "ST Payroll Other", "STPO"
STRUCTURE, PRODUCT = "STPT Monthly", "STPT-LOAN"
ROLE_USERS = {
	"hr_user": "HR User", "payroll": "Payroll Manager", "hr": "HR Manager",
	"accounts": "Accounts Manager", "system": "System Manager", "nobody": "Employee",
}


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
	for user, role in ROLE_USERS.items():
		_once("User", f"stpt_{user}@example.com", email=f"stpt_{user}@example.com", first_name=f"STPT {user}", send_welcome_email=0, roles=[{"role": role}])
	frappe.db.commit()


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
	for doctype in ("Salary Slip", "Payroll Entry", "Journal Entry", "Salary Structure Assignment", "Loan Repayment Schedule", "Loan"):
		for child in set(child_of(doctype)):
			frappe.db.sql(f"delete c from `tab{child}` c join `tab{doctype}` p on p.name = c.parent where p.company in %s", (companies,))
	for doctype in (
		"Salary Slip", "Payroll Entry", "Journal Entry", "GL Entry", "Payment Ledger Entry", "Additional Salary", "Salary Structure Assignment",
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


def loan(applicant, amount=120000, periods=12):
	"""Disbursed two months ago; scheduler simulated up to today."""
	from lending.loan_management.doctype.process_loan_demand.process_loan_demand import process_daily_loan_demands
	from lending.loan_management.doctype.process_loan_interest_accrual.process_loan_interest_accrual import process_loan_interest_accrual_for_loans

	paid_out, first_due = month(-2)[0], month(-2)[1]
	doc = frappe.get_doc({
		"doctype": "Loan", "applicant_type": "Employee", "applicant": applicant, "company": COMPANY, "loan_product": PRODUCT,
		"loan_amount": amount, "repayment_method": "Repay Over Number of Periods", "repayment_periods": periods,
		"repayment_start_date": first_due, "posting_date": paid_out, "rate_of_interest": 12, "repay_from_salary": 1,
	}).insert()
	doc.submit()
	d = frappe.get_doc({
		"doctype": "Loan Disbursement", "against_loan": doc.name, "disbursement_date": paid_out, "posting_date": paid_out,
		"repayment_start_date": first_due, "company": COMPANY, "disbursed_amount": amount,
	}).insert()
	d.submit()
	process_loan_interest_accrual_for_loans(nowdate(), PRODUCT, doc.name, company=COMPANY)
	process_daily_loan_demands(nowdate(), PRODUCT, doc.name)
	frappe.db.commit()
	return doc.name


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
