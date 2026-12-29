"""What has to be true before a payroll run is submitted officially, and what will be submitted.

Nothing here changes a business document. The accounting preview lets HRMS book the real Journal
Entries and rolls them back, so its accounts and totals are not a second calculation.
"""
import hashlib
import json

import frappe
from frappe.utils import cint, flt, formatdate, getdate, nowdate, strip_html

from st_automation.payroll import access, drafts, eligibility, jobs, period, reconcile, review
from st_automation.payroll.extensions import service

_SLIP_AMOUNTS = ("gross_pay", "total_deduction", "total_loan_repayment", "net_pay", "rounded_total", "payment_days", "total_working_days", "absent_days", "leave_without_pay")
_TABLES = ("earnings", "deductions", "employer_contributions")


def load(name):
	"""The run as stored: the entry, its live slips, their components and loan rows."""
	entry = frappe.db.get_value("Payroll Entry", name, [
		"name", "company", "start_date", "end_date", "posting_date", "docstatus", "st_managed", "st_run_type", "currency", "exchange_rate",
		"cost_center", "payroll_payable_account", "salary_slips_submitted"], as_dict=True)
	if not entry:
		frappe.throw(f"Payroll Entry {name} not found.")
	lending = frappe.get_meta("Salary Slip").has_field("total_loan_repayment")
	slips = frappe.get_all("Salary Slip", filters={"payroll_entry": name, "docstatus": ["<", 2]}, order_by="employee_name, name", fields=[
		"name", "modified", "docstatus", "company", "start_date", "end_date", "employee", "employee_name", "currency", "journal_entry", "salary_structure",
		*(f for f in _SLIP_AMOUNTS if lending or f != "total_loan_repayment")])
	by_name = {s.name: s for s in slips}
	for s in slips:
		s.update(components=[], loans=[], total_loan_repayment=flt(s.get("total_loan_repayment")))
	if slips:
		for d in frappe.get_all("Salary Detail", filters={"parenttype": "Salary Slip", "parent": ["in", list(by_name)], "parentfield": ["in", _TABLES]},
				fields=["parent", "parentfield", "salary_component", "amount", "additional_salary", "do_not_include_in_total", "do_not_include_in_accounts"], order_by="parent, parentfield, idx"):
			by_name[d.parent].components.append(d)
		if lending:
			for d in frappe.get_all("Salary Slip Loan", filters={"parenttype": "Salary Slip", "parent": ["in", list(by_name)], "total_payment": [">", 0]},
					fields=["parent", "name", "loan", "loan_product", "principal_amount", "interest_amount", "total_payment"], order_by="parent, idx"):
				by_name[d.parent].loans.append(d)
	return entry, slips


def approved(entry, slips, excluded):
	"""Everything the confirmation covers. Any difference makes the confirmation worthless."""
	settings = frappe.get_cached_doc("Payroll Settings")
	centers, held = frappe.get_doc("Payroll Entry", entry.name), withheld(entry)
	return {
		"company": entry.company, "payroll_entry": entry.name, "run_type": entry.st_run_type,
		"start_date": str(entry.start_date), "end_date": str(entry.end_date), "posting_date": str(entry.posting_date),
		"accounting": {
			"currency": entry.currency, "exchange_rate": flt(entry.exchange_rate), "payable": entry.payroll_payable_account, "cost_center": entry.cost_center,
			"employee_wise": cint(settings.process_payroll_accounting_entry_based_on_employee), "loan_accounting": loan_accounting(entry.company),
			"components": sorted([a.parent, a.account or "", a.get("liability_account") or ""] for a in _component_accounts(entry.company, _components(slips))),
		},
		"exclusions": sorted([x.name, x.status, x.employee] for x in excluded.values()),
		"employees": [{
			"employee": s.employee, "salary_slip": s.name, "modified": str(s.modified), **{f: flt(s[f], 6) for f in _SLIP_AMOUNTS},
			"components": [[d.parentfield, d.salary_component, flt(d.amount, 6), d.additional_salary or ""] for d in s.components],
			"cost_centers": sorted([c or "", flt(p)] for c, p in centers.get_payroll_cost_centers_for_employee(s.employee, s.salary_structure).items()),
			"withheld": s.employee in held,
			"loans": [[d.loan, *_loan_accounts(d.loan), flt(d.principal_amount, 6), flt(d.interest_amount, 6), flt(d.total_payment, 6)] for d in s.loans],
		} for s in slips],
	}


def withheld(entry):
	"""Employees whose salary HRMS books but keeps out of the normal salary payment."""
	from hrms.payroll.doctype.payroll_entry.payroll_entry import get_salary_withholdings

	return set(get_salary_withholdings(entry.start_date, entry.end_date, pluck="employee"))


def _loan_accounts(loan):
	"""Where Lending books the parts of a repayment: principal, interest, penalties, additional interest."""
	x = frappe.db.get_value("Loan", loan, ["loan_account", "loan_product"], as_dict=True) or frappe._dict()
	return [x.loan_account or "", *(a or "" for a in frappe.db.get_value("Loan Product", x.loan_product, ["interest_receivable_account", "penalty_receivable_account", "additional_interest_receivable"]) or ("", "", ""))]


def snapshot_of(data):
	return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:32]


def loan_accounting(company):
	return cint(frappe.db.get_value("Company", company, "enable_loan_accounting")) if frappe.db.has_column("Company", "enable_loan_accounting") else 0


def _components(slips):
	return sorted({d.salary_component for s in slips for d in s.components})


def _component_accounts(company, components):
	if not components:
		return []
	return frappe.get_all("Salary Component Account", filters={"parenttype": "Salary Component", "company": company, "parent": ["in", components]}, fields=["parent", "account", "liability_account"])


def problems(entry, slips, state, people):
	"""Every reason against submitting, each with the record it is about."""
	found = []

	def add(code, message, doctype=None, name=None, **more):
		found.append({"code": code, "message": message, "document_type": doctype, "document_name": name, **more})

	reviewed = review.build(state, people)
	run = next((r for r in state["runs"] if r["name"] == entry.name), None)
	if not entry.st_managed or entry.docstatus != 1 or not run:
		add("not_managed", f"Payroll Entry {entry.name} was not prepared in HR Operations. Submit it in Desk after a review.", "Payroll Entry", entry.name)
		return found
	try:
		period.month(entry.start_date, entry.end_date)
	except frappe.ValidationError as e:
		frappe.clear_messages()
		add("period", strip_html(str(e)), "Payroll Entry", entry.name)
	if getdate(entry.start_date) > getdate(nowdate()):
		add("future", f"This period has not started. Official submission opens on {formatdate(entry.start_date)}.")
	if not any(s.docstatus == 0 for s in slips):
		add("no_drafts", "There are no draft salary slips to submit.")
	if entry.st_run_type == "Supplementary" and state["main_entry"] and not state["main_completed"]:
		add("main_first", f"The main payroll {state['main_entry']} must be submitted and accounted for first.", "Payroll Entry", state["main_entry"])
	for s in slips:
		if s.docstatus == 1:
			add("partly_submitted", f"{s.employee_name}: salary slip {s.name} of this run is already submitted. Finance has to review the run before the rest can be submitted.", "Salary Slip", s.name)
		if s.company != entry.company or s.start_date < entry.start_date or s.end_date > entry.end_date or s.currency != entry.currency:
			add("wrong_slip", f"{s.employee_name}: salary slip {s.name} belongs to another company, period or currency.", "Salary Slip", s.name)
		if s.net_pay < 0:
			add("held", f"{s.employee_name} is held: net pay is negative. Correct the loan, attendance or salary structure, or exclude the employee.", "Salary Slip", s.name, employee=s.employee)
	for r in reviewed["rows"]:
		if r["category"] == "failed" and r["payroll_entry"] == entry.name:
			add("failed", f"{r['employee_name']} could not be calculated: {r['issue']} Recalculate or exclude the employee.", "Employee", r["employee"], employee=r["employee"])
	employees = [s.employee for s in slips]
	for employee, x in people["exclusions"].items():
		if employee in employees and x.status == "Excluded":
			add("excluded", f"{employee} is excluded from this payroll ({x.name}) and cannot be submitted.", "Payroll Exclusion", x.name, employee=employee)
	if employees and frappe.db.count("Employee", {"name": ["in", employees], "company": entry.company}) != len(set(employees)):
		add("wrong_company", "At least one employee of this run now belongs to another company.")
	_duplicates(entry, slips, employees, add)
	_accounts(entry, slips, add)
	_loans(entry, slips, add)
	return found


def _duplicates(entry, slips, employees, add):
	if not employees:
		return
	for d in frappe.db.sql(
		"""select name, employee_name, docstatus, payroll_entry from `tabSalary Slip` where employee in %(employees)s and docstatus < 2
			and start_date <= %(end)s and end_date >= %(start)s and name not in %(own)s""",
		{"employees": employees, "own": [s.name for s in slips], "start": entry.start_date, "end": entry.end_date}, as_dict=True,
	):
		add("duplicate", f"{d.employee_name} already has {'submitted' if d.docstatus else 'draft'} salary slip {d.name} for this period. Paying again would be a duplicate.", "Salary Slip", d.name)


def _accounts(entry, slips, add):
	company = entry.company
	known = {a.name: a for a in frappe.get_all("Account", filters={"company": company}, fields=["name", "is_group", "disabled", "account_type", "account_currency"])}

	def check(account, what, doctype, name):
		a = known.get(account)
		if not account:
			add("account", f"{what} is not set for {company}.", doctype, name)
		elif not a:
			add("account", f"{what}: {account} is not an account of {company}.", doctype, name)
		elif a.is_group or a.disabled:
			add("account", f"{what}: {account} is {'a group account' if a.is_group else 'disabled'}.", "Account", account)
		return a

	payable = check(entry.payroll_payable_account, "The payroll payable account", "Company", company)
	if payable and payable.account_type != "Payable":
		add("account", f"The payroll payable account {payable.name} must have the account type Payable.", "Account", payable.name)
	if payable and payable.account_currency != entry.currency:
		add("account", f"The payroll payable account {payable.name} is in {payable.account_currency}, the payroll in {entry.currency}.", "Account", payable.name)

	booked = [d for s in slips for d in s.components if flt(d.amount) and not (d.do_not_include_in_total and d.do_not_include_in_accounts)]
	# HRMS books the recovery of an Employee Advance to the account of the advance.
	extra = list({d.additional_salary for d in booked if d.additional_salary})
	advances = set(frappe.get_all("Additional Salary", filters={"name": ["in", extra], "ref_doctype": "Employee Advance"}, pluck="name")) if extra else set()
	accounts = {a.parent: a for a in _component_accounts(company, _components(slips))}
	for component in sorted({d.salary_component for d in booked if d.additional_salary not in advances}):
		check((accounts.get(component) or {}).get("account"), f"The account of salary component {component}", "Salary Component", component)
	for component in sorted({d.salary_component for d in booked if d.parentfield == "employer_contributions"}):
		check((accounts.get(component) or {}).get("liability_account"), f"The liability account of employer contribution {component}", "Salary Component", component)

	center = frappe.db.get_value("Cost Center", entry.cost_center, ["company", "is_group", "disabled"], as_dict=True) if entry.cost_center else None
	if not center or center.company != company or center.is_group or center.disabled:
		add("cost_center", f"Set a usable default Cost Center for {company}. The payroll uses {entry.cost_center or 'none'}.", "Company", company)


def _loans(entry, slips, add):
	rows = [d for s in slips for d in s.loans]
	if not rows:
		return
	company, total = entry.company, sum(flt(d.total_payment) for d in rows)
	money = lambda v: frappe.format_value(v, {"fieldtype": "Currency"}, currency=entry.currency)  # noqa: E731
	names = sorted({d.loan for d in rows})
	on = loan_accounting(company)
	if not on:
		who = [s.employee for s in slips if s.loans]
		add("loan_accounting", (
			f"This payroll deducts loan repayments of {money(total)} from {len(who)} employee(s), but loan accounting is switched off for {company}. "
			f"The repayments would reduce the loans without a ledger entry, and {money(total)} would stay in {entry.payroll_payable_account} as salary that nobody is owed. "
			"Finance has to decide how these deductions are booked. Until then, exclude these employees and submit the others."
		), "Company", company, employees=who, amount=flt(total))
	loans = {x.name: x for x in frappe.get_all("Loan", filters={"name": ["in", names]}, fields=["name", "loan_product", "company", "applicant", "applicant_type", "docstatus", "status", "loan_account", "is_npa"])}
	owner = {d.loan: s.employee for s in slips for d in s.loans}
	fields = {"standard": "collection_offset_sequence_for_standard_asset", "npa": "collection_offset_sequence_for_sub_standard_asset", "written off": "collection_offset_sequence_for_written_off_asset"}
	missing, extras = set(), {d.loan for d in rows if flt(flt(d.total_payment) - flt(d.principal_amount) - flt(d.interest_amount), 2) > 0}
	with_interest = {d.loan for d in rows if flt(d.interest_amount)}
	for name in names:
		x = loans.get(name)
		if not x or x.docstatus != 1 or x.applicant_type != "Employee" or x.applicant != owner[name] or x.company != company or x.status == "Closed":
			add("loan", f"Loan {name} is not an open loan of {owner[name]} in {company}. Recalculate the draft.", "Loan", name, employee=owner[name])
			continue
		field = fields["written off" if x.status == "Written Off" else "npa" if x.is_npa else "standard"]
		order = frappe.get_cached_value("Loan Product", x.loan_product, field) or frappe.get_cached_value("Company", company, field)
		if not order:
			missing.add((field, x.loan_product))
		elif name in extras:
			absent = {"Penalty", "Additional Interest"} - set(frappe.get_all("Loan Demand Offset Detail", filters={"parent": order}, pluck="demand_type"))
			if absent:
				add("offset_order", (
					f"Loan {name} is overdue and this payroll repays penalties, but Loan Demand Offset Order {order} does not contain {' and '.join(sorted(absent))}. "
					"Lending would book that part as principal and leave the penalty open. Add it to the order."), "Loan Demand Offset Order", order, employee=owner[name])
		_, interest, *penalties = _loan_accounts(name)
		for account, what, needed in ((interest, "interest", name in with_interest), *((a, w, name in extras) for a, w in zip(penalties, ("penalty", "additional interest")))):
			if on and needed and not account:
				add("account", f"The {what} receivable account of Loan Product {x.loan_product} is not set. Lending cannot book that part of a repayment.", "Loan Product", x.loan_product)
	for field, product in sorted(missing):
		add("offset_sequence", f"Set {frappe.get_meta('Loan Product').get_label(field)} in Loan Product {product} or in Company {company}. Lending cannot book a loan repayment without it.", "Loan Product", product)
	for d in frappe.get_all("Loan Repayment", filters={"against_loan": ["in", names], "docstatus": 1, "value_date": [">", entry.end_date]}, fields=["name", "against_loan", "value_date"], order_by="value_date"):
		add("later_repayment", (
			f"Loan {d.against_loan} already has the later repayment {d.name} of {formatdate(d.value_date)}. Lending would cancel it and book it again in a separate job after the payroll. "
			"Exclude the employee, or have the loan settled in Lending and recalculate."), "Loan Repayment", d.name, employee=owner[d.against_loan])
	for d in frappe.db.sql(
		"""select s.name, s.employee, s.employee_name, l.loan, l.total_payment from `tabSalary Slip Loan` l join `tabSalary Slip` s on s.name = l.parent
			left join `tabLoan Repayment` r on r.name = l.loan_repayment_entry
			where l.parenttype = 'Salary Slip' and l.loan in %s and s.docstatus = 1 and l.total_payment > 0 and ifnull(r.docstatus, 0) != 1""", (names,), as_dict=True,
	):
		add("legacy_repayment", (
			f"{d.employee_name}: salary slip {d.name} already deducted {money(d.total_payment)} for loan {d.loan}, but no repayment was booked. The same instalment would be deducted twice. "
			"Finance has to review that salary slip. Exclude the employee until then."), "Salary Slip", d.name, employee=d.employee)
	if on:
		for d in loan_differences(company, [n for n in names if n in loans]):
			hint = f" {d.account} also holds {money(d.unassigned)} that names no loan. It may contain this one, which cannot be proved." if flt(d.unassigned, 2) else ""
			add("loan_ledger", (
				f"Loan {d.loan} of {owner[d.loan]}: Lending shows {money(d.lending)} of {d.kind} outstanding, but the ledger shows {money(d.ledger)} for this loan in {d.account or 'an account that is not set'}.{hint} "
				"It was probably paid out or repaid while loan accounting was off. Finance has to review it: a Journal Entry line in that account with this loan as its reference records an approved opening balance. "
				"Until then, exclude the employee."), "Loan", d.loan, employee=owner[d.loan])


def loan_differences(company, names):
	"""Loans whose own ledger entries do not show what Lending says is outstanding.

	The balance of the loan account proves nothing about one loan: the loans of others can hide it. Lending
	books every voucher against the loan, and a Journal Entry does so when its line refers to the loan. So
	an opening balance approved by Finance counts, and so does one that is reassigned within the account.
	"""
	if not names:
		return []
	from lending.loan_management.doctype.loan_repayment.loan_repayment import get_pending_principal_amount

	booked = {(r.loan, r.account): flt(r.balance) for r in frappe.db.sql(
		"""select against_voucher as loan, account, sum(debit) - sum(credit) as balance from `tabGL Entry`
			where company = %s and is_cancelled = 0 and against_voucher_type = 'Loan' and against_voucher in %s group by against_voucher, account""", (company, names), as_dict=True)}
	receivable = {"Interest": "interest_receivable_account", "Penalty": "penalty_receivable_account", "Additional Interest": "additional_interest_receivable"}
	due = {}
	for d in frappe.db.sql(
		"""select loan, demand_subtype as subtype, sum(outstanding_amount) as amount from `tabLoan Demand`
			where loan in %s and docstatus = 1 and demand_subtype in %s group by loan, demand_subtype""", (names, list(receivable)), as_dict=True):
		due.setdefault(d.loan, []).append(d)
	out = []
	for x in frappe.db.sql("select * from `tabLoan` where name in %s order by name", (names,), as_dict=True):
		principal = flt(get_pending_principal_amount(x))
		ledger = booked.get((x.name, x.loan_account), 0)
		if flt(abs(ledger - principal), 2) > 0.01:  # too little and too much are both unexplained
			out.append(frappe._dict(loan=x.name, account=x.loan_account, kind="principal", lending=principal, ledger=ledger))
		product = frappe.db.get_value("Loan Product", x.loan_product, list(receivable.values()), as_dict=True)
		interest = {}  # one account may collect several kinds
		for d in due.get(x.name, []):
			interest[product[receivable[d.subtype]]] = interest.get(product[receivable[d.subtype]], 0) + flt(d.amount)
		for account, amount in interest.items():
			ledger = booked.get((x.name, account), 0)
			if flt(amount - ledger, 2) > 0.01:
				out.append(frappe._dict(loan=x.name, account=account, kind="interest and penalties", lending=amount, ledger=ledger))
	for d in out:
		d.unassigned = flt(frappe.db.sql(
			"select sum(debit) - sum(credit) from `tabGL Entry` where company = %s and account = %s and is_cancelled = 0 and ifnull(against_voucher_type, '') != 'Loan'", (company, d.account))[0][0])
	return out


def totals(entry, slips):
	precision = frappe.get_precision("Salary Slip", "net_pay", currency=entry.currency)
	add = lambda values: round(sum(flt(v) for v in values), precision)  # noqa: E731
	loans = [d for s in slips for d in s.loans]
	principal, interest, total = (add(d[f] for d in loans) for f in ("principal_amount", "interest_amount", "total_payment"))
	rounding = not cint(frappe.db.get_single_value("Payroll Settings", "disable_rounded_total"))
	net = add(s.net_pay for s in slips)
	rounded = add(s.rounded_total for s in slips) if rounding else net
	return {
		"employee_count": len(slips), "gross_pay": add(s.gross_pay for s in slips), "deductions": add(s.total_deduction for s in slips),
		"loan_principal": principal, "loan_interest": interest, "loan_other": round(total - principal - interest, precision), "loan_repayment": total,
		"employer_contribution": add(d.amount for s in slips for d in s.components if d.parentfield == "employer_contributions"),
		"net_pay": net, "rounded_payable": rounded if rounded != net else None,
	}


def accounting_preview(entry, slips):
	"""The ledger lines of the accrual as HRMS books them, and of the loan repayments as Lending is
	configured. Rolls back the whole transaction."""
	with service(), drafts.undone():
		doc = frappe.get_doc("Payroll Entry", entry.name)
		doc.flags.ignore_permissions = True  # access was decided for the whole company payroll
		doc.flags.st_preview = True
		doc.make_accrual_jv_entry([])
		lines = ledger_lines("Journal Entry", doc.flags.st_journals or [])
		vouchers = len(doc.flags.st_journals or [])
	return {
		"accrual": lines, "journal_entries": vouchers, "loans": _repayment_lines(entry, slips) if loan_accounting(entry.company) else [],
		"debit": round(sum(x["debit"] for x in lines), 2), "credit": round(sum(x["credit"] for x in lines), 2),
	}


def ledger_lines(voucher_type, vouchers):
	if not vouchers:
		return []
	return [{"account": x.account, "root_type": x.root_type, "debit": flt(x.debit), "credit": flt(x.credit)} for x in frappe.db.sql(
		"""select g.account, a.root_type, sum(g.debit) as debit, sum(g.credit) as credit from `tabGL Entry` g join `tabAccount` a on a.name = g.account
		where g.voucher_type = %s and g.voucher_no in %s and g.is_cancelled = 0 group by g.account, a.root_type order by sum(g.debit) = 0, g.account""",
		(voucher_type, vouchers), as_dict=True)]


def _repayment_lines(entry, slips):
	credit = {}
	for s in slips:
		for d in s.loans:
			principal, interest, *penalties = _loan_accounts(d.loan)
			other = flt(d.total_payment) - flt(d.principal_amount) - flt(d.interest_amount)
			for account, amount in ((principal, d.principal_amount), (interest, d.interest_amount), (" or ".join(dict.fromkeys(penalties)), other)):
				if flt(amount, 2):
					credit[account] = flt(credit.get(account, 0) + flt(amount), 2)
	total = flt(sum(credit.values()), 2)
	if not total:
		return []
	return [{"account": entry.payroll_payable_account, "root_type": "Liability", "debit": total, "credit": 0}, *({"account": a, "root_type": "Asset", "debit": 0, "credit": v} for a, v in sorted(credit.items()))]


def explain(changes, slips):
	"""Changed amounts as the reviewer reads them: before, now, and what kind of record moved."""
	known = {s.name: s for s in slips}
	out = []
	for c in changes:
		slip, diff = known[c["salary_slip"]], c["changes"]
		reasons = [text for text, hit in (
			("loan repayment, instalment or penalty", any(k.startswith("loans:") or k == "total_loan_repayment" for k in diff)),
			("attendance or leave", any(k in diff for k in ("payment_days", "absent_days", "leave_without_pay", "total_working_days"))),
			("salary structure, assignment, incentive or additional salary", any(k.startswith(("earnings:", "deductions:", "employer_contributions:")) for k in diff)
				and not any(k in diff for k in ("payment_days", "absent_days", "leave_without_pay"))),
		) if hit]
		now = diff["net_pay"][1] if "net_pay" in diff else (None if "error" in diff else flt(slip.net_pay))
		out.append({
			"employee": slip.employee, "employee_name": slip.employee_name, "salary_slip": slip.name, "before": flt(slip.net_pay), "now": now,
			"difference": None if now is None else flt(now - flt(slip.net_pay), 6),
			"reason": diff.get("error") or f"Updated {' and '.join(reasons) or 'payroll records'}.",
		})
	return out


def context(name):
	entry, slips = load(name)
	state = reconcile.period_state(entry.company, entry.start_date, entry.end_date)
	return entry, slips, state, eligibility.evaluate(entry.company, entry.start_date, entry.end_date, state["rows"])


def confirmation(name):
	"""The authoritative summary for the final confirmation. Rolls back the current transaction."""
	company = require(name)
	entry, slips, state, people = context(name)
	blockers = problems(entry, slips, state, people)
	if jobs.is_active(company) or state["status"] == "processing":
		blockers.insert(0, {"code": "busy", "message": f"Payroll for {company} is already being processed. Wait for it to finish, then refresh."})
	data = approved(entry, slips, people["exclusions"])
	reviewed, held = review.build(state, people), withheld(entry)
	result = {
		"payroll_entry": name, "company": company, "start_date": str(entry.start_date), "end_date": str(entry.end_date), "posting_date": str(entry.posting_date),
		"run_type": entry.st_run_type, "currency": entry.currency, "precision": state["precision"], "snapshot": snapshot_of(data),
		"totals": totals(entry, slips), "loan_accounting": bool(loan_accounting(company)),
		"counts": {k: reviewed["counts"][k] for k in ("excluded", "submitted", "missing_structure", "not_prepared")} | {"pending": len(reviewed["pending"])},
		"employees": [{"employee": s.employee, "employee_name": s.employee_name, "salary_slip": s.name, "gross_pay": s.gross_pay, "deductions": s.total_deduction, "loan_repayment": s.total_loan_repayment, "net_pay": s.net_pay, "withheld": s.employee in held} for s in slips],
		"excluded": [{"employee": r["employee"], "employee_name": r["employee_name"], "reason": r["issue"]} for r in reviewed["rows"] if r["category"] in ("excluded", "missing_structure")],
		"accounting": None, "changes": [], "recalculated": False,
	}
	if not blockers:
		try:
			result["accounting"] = accounting_preview(entry, slips)
		except Exception as e:
			frappe.clear_messages()
			blockers.append({"code": "accounting", "message": f"The salary accrual cannot be booked: {strip_html(str(e))}"})
	if not blockers and not jobs.needed(company, [s.employee for s in slips]):  # a large run is calculated again when it starts
		result.update(changes=explain(drafts.changed_amounts(name), slips), recalculated=True)
	return {**result, "blockers": blockers, "can_submit": not blockers and not result["changes"]}


def require(name):
	"""Role, company and record access of the session user for submitting this run. Returns the company."""
	access.require("submit")
	if not frappe.db.exists("Payroll Entry", name):
		frappe.throw(f"Payroll Entry {name} not found.")
	entry = frappe.get_doc("Payroll Entry", name)
	access.require_document("submit", entry)
	access.require_payroll("submit", entry.company)
	access.require_company(entry.company, *(d for d in ("Journal Entry", "Loan Repayment") if frappe.db.exists("DocType", d)))
	return entry.company


def availability(state, reviewed):
	"""For each run with drafts: may it be submitted, and if not why. Quick, for every page load. The
	complete check is `confirmation`."""
	started = getdate(state["start_date"]) <= getdate(nowdate())
	out = []
	for run in sorted(state["runs"], key=lambda r: r["run_type"] == "Supplementary"):
		rows = [r for r in reviewed["rows"] if r["payroll_entry"] == run["name"]]
		count = {c: sum(r["category"] == c for r in rows) for c in ("ready", "held", "failed")}
		if not (count["ready"] or count["held"]):
			continue
		reason = None
		if not access.can("submit"):
			reason = "Only an HR Manager or System Manager can submit payroll officially."
		elif not started:
			reason = f"This period has not started. Official submission opens on {formatdate(state['start_date'])}."
		elif run["submitted_count"]:
			reason = "Part of this run is already submitted. Finance has to review it first."
		elif run["run_type"] == "Supplementary" and state["main_entry"] and not state["main_completed"]:
			reason = "The main payroll must be submitted first."
		elif count["held"] or count["failed"]:
			parts = [f"{count[c]} {text}" for c, text in (("held", "held because of negative net pay"), ("failed", "not calculated")) if count[c]]
			reason = f"Correct or exclude every employee who is not ready: {' and '.join(parts)}."
		out.append({"payroll_entry": run["name"], "run_type": run["run_type"], "employees": count["ready"], "allowed": not reason, "reason": reason})
	if out:
		return {**out[0], "runs": out}
	return {"allowed": False, "reason": "There are no draft salary slips to submit." if access.can("submit") else "Only an HR Manager or System Manager can submit payroll officially.", "runs": []}
