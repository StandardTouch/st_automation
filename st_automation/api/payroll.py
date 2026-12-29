import frappe
from frappe.utils import (
	nowdate, getdate, cint, add_months, get_last_day
)
import json
from st_automation.payroll import access, corrections, drafts, eligibility, exclusions, jobs, payslips, period, preflight, reconcile, review, submission
from st_automation.api.utils import (
	success_response, error_response, safe_float, safe_int
)


def _assert_hr_admin():
	"""Raises PermissionError unless the caller may prepare payroll."""
	access.require("prepare")


def _assert_employee_access(employees, doctype):
	"""Creating a `doctype` for employees needs access to them and to that document type."""
	_assert_hr_admin()
	access.require_employees(employees, doctype)


def _reason(e, fallback):
	"""Messages thrown for the user are shown as they are; anything else stays in the error log."""
	return (isinstance(e, frappe.ValidationError) and frappe.utils.strip_html(str(e))) or fallback


def _period_overview(company, start_date, end_date):
	"""Employees and documents of one period, from the shared rules."""
	state = reconcile.period_state(company, start_date, end_date)
	people = eligibility.evaluate(company, start_date, end_date, state["rows"])
	if state["status"] == "ready" and not people["pending"]:
		state.update(status="nothing_to_process", status_label=reconcile.LABELS["nothing_to_process"])
	return state, people


def _overview(company, start_date, end_date):
	"""Everything the payroll page shows of one period. Every change answers with it again."""
	state, people = _period_overview(company, start_date, end_date)
	reviewed = review.build(state, people)
	state["submission"] = preflight.availability(state, reviewed)
	people.pop("exclusions")  # complete records, with remarks not everybody may read
	return {
		"company": company,
		"period_token": eligibility.period_token(start_date, end_date),
		**people,
		"eligible_count": len(people["eligible"]),
		"excluded_count": len(people["excluded"]),
		"pending_count": len(people["pending"]),
		"payroll": state,
		"review": reviewed,
		"test_mode": period.test_mode(),
		"actions": {a: access.can(a) for a in ("prepare", "exclude", "prepare_supplementary", "view_exclusions", "view_loans", "submit")},
		"exclusion_reasons": exclusions.reasons(),
		"job": jobs.state(company),
		"submissions": submission.history(company, start_date, end_date),
	}


@frappe.whitelist()
def get_payroll_eligibility(company, start_date, end_date):
	"""Read-only: who a payroll run would include/exclude, what already exists for the
	period, and the snapshot to confirm."""
	access.require("view")
	if not company or not start_date or not end_date:
		return error_response("Company, start date and end date are required.")
	access.require_payroll("view", company)
	try:
		start_date, end_date = period.month(start_date, end_date)
		return success_response(_overview(company, start_date, end_date))
	except frappe.PermissionError:
		raise
	except Exception as e:
		return error_response(_reason(e, "Error loading payroll eligibility"), e)


# ── Bulk salary structure assignment ──────────────────────────────────────────

def _validate_bulk_assignments(rows, valid_structures, employee_company, already_assigned, joining_dates=None):
	"""Validate proposed assignments. Returns a list of {index, employee, errors}.

	`valid_structures` is a set of usable structure names, `employee_company` maps
	active employee -> company, `already_assigned` is a set of employee ids that
	already have a submitted assignment on/after the requested date.
	"""
	problems = []
	seen = set()
	for i, row in enumerate(rows):
		errors = []
		emp = (row.get("employee") or "").strip()
		if not emp:
			errors.append("Employee is required.")
		elif emp in seen:
			errors.append("Employee is listed more than once.")
		elif emp not in employee_company:
			errors.append("Employee is not an active employee.")
		seen.add(emp)
		if emp in already_assigned:
			errors.append("Employee already has a salary structure assignment.")
		if (row.get("salary_structure") or "") not in valid_structures:
			errors.append("Choose a submitted, active salary structure.")
		if safe_float(row.get("base")) <= 0:
			errors.append("Base salary must be greater than zero.")
		if not row.get("from_date"):
			errors.append("Effective date is required.")
		else:
			try:
				frm = getdate(row.get("from_date"))
				joined = (joining_dates or {}).get(emp)
				if joined and frm < getdate(joined):
					errors.append(f"Effective date cannot be before the joining date ({joined}).")
			except Exception:
				errors.append("Effective date is not a valid date.")
		if errors:
			problems.append({"index": i, "employee": emp, "errors": errors})
	return problems


@frappe.whitelist()
def get_unassigned_employees(company=None):
	"""Read-only: active employees with no submitted salary structure assignment."""
	_assert_hr_admin()
	filters = [["status", "=", "Active"], *access.filters("Employee", company)]
	try:
		employees = frappe.get_all("Employee", filters=filters, fields=["name", "employee_name", "designation"], order_by="employee_name asc")
		assigned = {r.employee for r in frappe.db.sql(
			"SELECT DISTINCT employee FROM `tabSalary Structure Assignment` WHERE docstatus = 1", as_dict=True)}
		return success_response([e for e in employees if e["name"] not in assigned])
	except Exception as e:
		return error_response("Error loading unassigned employees", e)


@frappe.whitelist()
def bulk_assign_salary_structure(assignments, company, dry_run=1, confirmed=0):
	"""Validate, preview and (only when explicitly confirmed) create assignments.

	`dry_run` defaults to 1: nothing is written, the response lists per-row
	validation problems. A real write needs dry_run=0 AND confirmed=1 AND zero
	validation problems, and is all-or-nothing (rolled back on any error).
	"""
	_assert_hr_admin()
	if company:
		access.require_company(company, "Employee", "Salary Structure", "Salary Structure Assignment")
	try:
		rows = assignments
		if isinstance(rows, str):
			rows = json.loads(rows)
		if not isinstance(rows, list) or not rows:
			return error_response("Select at least one employee.")
		if len(rows) > 200:
			return error_response("Too many rows in one batch (maximum 200).")
		if not company:
			return error_response("Company is required.")

		access.require_employees([(r.get("employee") or "").strip() for r in rows], "Salary Structure Assignment")
		valid_structures = set(frappe.get_all(
			"Salary Structure",
			filters={"docstatus": 1, "is_active": "Yes", "company": company},
			pluck="name",
		))
		emp_rows = frappe.get_all("Employee", filters={"status": "Active", "company": company}, fields=["name", "date_of_joining"])
		joining = {e["name"]: e["date_of_joining"] for e in emp_rows if e.get("date_of_joining")}
		employee_company = {e["name"]: company for e in emp_rows}
		already = {r.employee for r in frappe.db.sql(
			"SELECT DISTINCT employee FROM `tabSalary Structure Assignment` WHERE docstatus = 1", as_dict=True)}

		problems = _validate_bulk_assignments(rows, valid_structures, employee_company, already, joining)
		preview = [{
			"employee": r.get("employee"), "salary_structure": r.get("salary_structure"),
			"base": safe_float(r.get("base")), "from_date": r.get("from_date"),
		} for r in rows]

		if cint(dry_run) or problems:
			return success_response({"dry_run": True, "valid": not problems, "problems": problems, "preview": preview},
				message="Preview only. No assignments were created." if not problems else "Fix the listed problems first.")
		if not cint(confirmed):
			return error_response("Explicit confirmation is required to create assignments.")

		created = []
		try:
			for r in rows:
				doc = frappe.new_doc("Salary Structure Assignment")
				doc.employee = r["employee"]
				doc.salary_structure = r["salary_structure"]
				doc.from_date = r["from_date"]
				doc.company = company
				doc.base = safe_float(r["base"])
				doc.flags.ignore_permissions = True
				doc.insert(ignore_permissions=True)
				doc.submit()
				created.append(doc.name)
		except Exception:
			frappe.db.rollback()
			raise
		frappe.db.commit()
		return success_response({"created": created, "count": len(created)}, message=f"Created {len(created)} salary structure assignment(s).")
	except frappe.PermissionError:
		raise
	except Exception as e:
		return error_response(f"Failed to bulk assign salary structures: {str(e)}", e)


@frappe.whitelist()
def get_payroll_dashboard_summary(company=None, month=None, year=None):
	"""
	Command Center API: Single call returning all payroll readiness metrics,
	loan alerts, pending incentives, and structure coverage.
	"""
	access.require("view")
	if not company:
		company = frappe.defaults.get_user_default("company") or frappe.db.get_single_value("Global Defaults", "default_company")
	if not company:
		first = frappe.get_all("Company", limit=1, pluck="name")
		company = first[0] if first else ""
	access.require_payroll("view", company)
	try:

		today = getdate()
		current_month = int(month) if month else today.month
		current_year = int(year) if year else today.year

		# Calculate date range for selected period
		start_date = getdate(f"{current_year}-{current_month:02d}-01")
		end_date = get_last_day(start_date)

		# 1. Total Active Employees
		active_employees = frappe.db.count("Employee", {"status": "Active", "company": company} if company else {"status": "Active"})

		# 2. Employees payroll would pay, and those it would leave out
		state, people = _period_overview(company, start_date, end_date)
		assigned_count = len(people["eligible"])
		missing_structure_count = len(people["excluded"])
		payable_count = assigned_count + missing_structure_count

		# 3. Active Loans
		active_loans_count = None  # not shown to roles that may not look at loans
		if access.can("view_loans") and _allowed_here("Loan", company):
			active_loans_count = len(_employee_loans(company, status=["in", ["Sanctioned", "Disbursed", "Partially Disbursed"]]))

		# 4. Pending Incentives / Additional Salaries for this period
		pending_incentives_count = 0
		total_incentives_amount = 0.0
		if _allowed_here("Additional Salary", company):
			incentives = frappe.get_all(
				"Additional Salary",
				fields=["amount", "employee"],
				filters=[
					["docstatus", "in", [0, 1]],
					["payroll_date", "between", [start_date, end_date]],
					*access.filters("Additional Salary", company),
				]
			)
			pending_incentives_count = len(incentives)
			total_incentives_amount = sum([safe_float(i.amount) for i in incentives])

		readiness_score = int(assigned_count / payable_count * 100) if payable_count else 100

		return success_response({
			"company": company,
			"period_month": current_month,
			"period_year": current_year,
			"start_date": str(start_date),
			"end_date": str(end_date),
			"active_employees": active_employees,
			"assigned_structure_count": assigned_count,
			"missing_structure_count": missing_structure_count,
			"active_loans_count": active_loans_count,
			"pending_incentives_count": pending_incentives_count,
			"total_incentives_amount": total_incentives_amount,
			"processed_slips_count": state["total_processed"],
			**{k: state[k] for k in ("currency", "precision", "draft_count", "submitted_count", "held_count", "total_gross", "total_deductions", "total_net_payout")},
			"readiness_score": readiness_score,
			"payroll_status": state["status"],
			"payroll_status_label": state["status_label"],
			"pending_count": len(people["pending"]),
			"excluded_employees_count": len(people["exclusions"]),
			"is_fully_processed": state["status"] in ("payroll_completed", "payment_completed") and not people["pending"] and not people["exclusions"]
		})
	except frappe.PermissionError:
		raise
	except Exception as e:
		return error_response("Error loading payroll dashboard summary", e)


def _allowed_here(doctype, company):
	names = access.allowed("Company", doctype)
	return bool(frappe.db.exists("DocType", doctype)) and (not names or company in names)


def _employee_loans(company=None, fields=("name",), limit=None, **conditions):
	"""Submitted loans of employees the user may see. Applicant is a dynamic link, which native
	User Permissions do not look at, so employee limits are applied here."""
	filters = [["docstatus", "=", 1], ["applicant_type", "=", "Employee"], *access.filters("Loan", company)]
	filters += [[k, *v] for k, v in conditions.items()]
	names = access.allowed("Employee", "Loan")
	if names:
		filters.append(["applicant", "in", names])
	hidden = access.filters("Employee")
	if hidden:
		filters.append(["applicant", "in", frappe.get_all("Employee", filters=hidden, pluck="name") or [""]])
	return frappe.get_all("Loan", filters=filters, fields=list(fields), order_by="creation desc", limit_page_length=limit)


# BUG-14: components the bonus screens offer; created on demand so the dropdowns never hit "Could not find Salary Component".
_BONUS_COMPONENTS = ("Incentive", "Performance Bonus", "Commission", "Festival Bonus", "Bonus")


def _ensure_bonus_component(name):
	if name in _BONUS_COMPONENTS and not frappe.db.exists("Salary Component", name):
		frappe.get_doc({"doctype": "Salary Component", "salary_component": name, "type": "Earning"}).insert(ignore_permissions=True)


def _has_left(employee):
	status, relieving = frappe.db.get_value("Employee", employee, ["status", "relieving_date"])
	return status == "Left" or bool(relieving and getdate(relieving) < getdate(nowdate()))


@frappe.whitelist()
def quick_add_incentive(employee, amount, salary_component=None, payroll_date=None, notes=None,
                          is_recurring=0, from_date=None, to_date=None):
	"""
	Quick 2-click bonus/incentive creator. Creates standard Additional Salary
	doc — including ERPNext's own `is_recurring`/`from_date`/`to_date` fields
	(a real, already-supported feature this UI never exposed), so a monthly
	allowance can be set up once instead of HR re-adding the same one-time
	incentive by hand every single payroll cycle.
	"""
	_assert_employee_access([employee], "Additional Salary")
	try:
		if not employee or not amount:
			return error_response("Employee and Amount are required.")

		amt = safe_float(amount)
		if amt <= 0:
			return error_response("Incentive amount must be greater than zero.")
		if amt > 10000000:
			return error_response("Incentive amount is unrealistically large. Please check the figure.")
		if not frappe.db.exists("Employee", employee):
			return error_response(f"Employee {employee} not found.")
		if _has_left(employee):
			return error_response("This employee has already left, so an incentive can't be added.")

		recurring = bool(cint(is_recurring))
		if recurring and not from_date:
			return error_response("A start date is required for a recurring incentive.")

		if not payroll_date:
			payroll_date = from_date if recurring else nowdate()

		# Auto-detect earning salary component if not passed
		if not salary_component:
			components = frappe.get_all(
				"Salary Component",
				filters={"type": "Earning"},
				pluck="name",
				limit=5
			)
			# Look for Incentive / Bonus or pick first
			salary_component = next((c for c in components if "incentive" in c.lower() or "bonus" in c.lower()), components[0] if components else "Incentive")

		_ensure_bonus_component(salary_component)

		# Create Additional Salary document
		doc = frappe.new_doc("Additional Salary")
		doc.employee = employee
		doc.company = frappe.db.get_value("Employee", employee, "company")
		doc.salary_component = salary_component
		doc.amount = amt
		doc.payroll_date = payroll_date
		doc.overwrite_salary_structure_amount = 0
		doc.deduct_full_tax_on_selected_payroll_date = 0
		doc.is_recurring = 1 if recurring else 0
		if recurring:
			doc.from_date = from_date
			# ERPNext's own Additional Salary validation requires BOTH
			# from_date and to_date for a recurring entry — there's no
			# built-in "ongoing indefinitely" option. Defaulting to 5 years
			# out when the user leaves it blank approximates "ongoing"
			# without leaving this a broken required field the UI called
			# optional.
			doc.to_date = to_date or add_months(getdate(from_date), 60)
		if notes:
			doc.description = notes

		doc.insert(ignore_permissions=True)
		doc.submit()
		frappe.db.commit()

		emp_name = frappe.db.get_value("Employee", employee, "employee_name") or employee
		recurring_note = f" (recurring from {from_date}{' to ' + to_date if to_date else ', ongoing'})" if recurring else ""

		return success_response({
			"name": doc.name,
			"employee": employee,
			"employee_name": emp_name,
			"amount": amt,
			"salary_component": salary_component,
			"payroll_date": payroll_date,
			"is_recurring": recurring,
		}, message=f"Added incentive of ₹{amt:,.2f} for {emp_name}{recurring_note}!")
	except Exception as e:
		return error_response(f"Error adding incentive: {str(e)}", e)


@frappe.whitelist()
def bulk_add_incentives(incentives):
	"""
	Adds multiple employee bonuses in a single batch transaction.
	Expects JSON array: [{"employee": "HR-EMP-001", "amount": 5000, "component": "Performance Bonus", "notes": "Q3 Target"}]
	"""
	try:
		if isinstance(incentives, str):
			incentives = json.loads(incentives)

		if not incentives or not isinstance(incentives, list):
			return error_response("Invalid incentives list provided.")
		_assert_employee_access([i.get("employee") for i in incentives if i.get("employee")], "Additional Salary")

		created_records = []
		errors = []

		# All-or-nothing (BUG-14): validate every row first, save nothing if any is bad.
		for idx, item in enumerate(incentives):
			if not item.get("employee") or safe_float(item.get("amount")) <= 0:
				errors.append(f"Row {idx+1}: Missing employee or invalid amount.")
			elif not frappe.db.exists("Employee", item.get("employee")):
				errors.append(f"Row {idx+1}: Employee {item.get('employee')} not found.")
			elif _has_left(item.get("employee")):
				errors.append(f"Row {idx+1}: {item.get('employee')} has already left.")
		if errors:
			return error_response("No bonus entries were recorded. " + " | ".join(errors[:3]))

		# Default component may not exist on a fresh site.
		for _c in {i.get("component") or "Incentive" for i in incentives}:
			_ensure_bonus_component(_c)

		frappe.db.savepoint("bulk_incentives")  # all-or-nothing (BUG-14): any failing row undoes the rest
		for idx, item in enumerate(incentives):
			emp = item.get("employee")
			amt = safe_float(item.get("amount"))
			comp = item.get("component") or "Incentive"
			notes = item.get("notes") or "Bulk Bonus Entry"
			pdate = item.get("payroll_date") or nowdate()

			if not emp or amt <= 0:
				errors.append(f"Row {idx+1}: Missing employee or invalid amount.")
				continue
			if not frappe.db.exists("Employee", emp):
				errors.append(f"Row {idx+1}: Employee {emp} not found.")
				continue

			try:
				doc = frappe.new_doc("Additional Salary")
				doc.employee = emp
				doc.company = frappe.db.get_value("Employee", emp, "company")
				doc.salary_component = comp
				doc.amount = amt
				doc.payroll_date = pdate
				doc.overwrite_salary_structure_amount = 0
				doc.description = notes
				doc.insert(ignore_permissions=True)
				doc.submit()
				created_records.append({"employee": emp, "amount": amt, "name": doc.name})
			except Exception as row_err:
				errors.append(f"Employee {emp}: {str(row_err)}")

		if errors:
			frappe.db.rollback(save_point="bulk_incentives")
			return error_response("No bonus entries were recorded. Fix these rows and submit again: " + " | ".join(errors[:3]))
		frappe.db.commit()
		msg = f"Successfully recorded {len(created_records)} bonus entries!"
		return success_response({
			"created_count": len(created_records),
			"errors": errors
		}, message=msg)
	except Exception as e:
		return error_response(f"Error in bulk bonus entry: {str(e)}", e)


@frappe.whitelist()
def get_loan_preview(employee, amount, tenure_months, loan_product=None):
	"""
	Auto-calculates loan EMI installment and runs pre-flight sanity checks.
	Enforces moratorium = 0 and checks Company loan accrual prerequisites.
	"""
	_assert_employee_access([employee], "Loan")
	try:
		amt = safe_float(amount)
		tenure = safe_int(tenure_months, 12)
		if amt <= 0 or tenure <= 0:
			return error_response("Amount and tenure must be positive numbers.")
		if tenure > 120:
			return error_response("Tenure cannot exceed 120 months (10 years).")

		emp_data = frappe.db.get_value("Employee", employee, ["employee_name", "company", "department", "designation"], as_dict=True)
		if not emp_data:
			return error_response(f"Employee {employee} not found.")

		company = emp_data.company

		# Pre-flight check on Company Loan configuration
		company_doc = frappe.get_doc("Company", company)
		has_accrual_freq = bool(getattr(company_doc, "loan_accrual_frequency", None))

		# Estimate monthly installment (Principal / Tenure for 0% interest advance, or standard amortization)
		rate_of_interest = 0.0
		if loan_product and frappe.db.exists("Loan Product", loan_product):
			rate_of_interest = safe_float(frappe.db.get_value("Loan Product", loan_product, "rate_of_interest"))

		if rate_of_interest > 0:
			monthly_rate = (rate_of_interest / 100.0) / 12.0
			emi = (amt * monthly_rate * ((1 + monthly_rate) ** tenure)) / (((1 + monthly_rate) ** tenure) - 1)
		else:
			emi = amt / tenure

		total_repayment = emi * tenure
		total_interest = max(0.0, total_repayment - amt)

		return success_response({
			"employee": employee,
			"employee_name": emp_data.employee_name,
			"company": company,
			"principal_amount": amt,
			"tenure_months": tenure,
			"interest_rate": rate_of_interest,
			"monthly_installment": round(emi, 2),
			"total_repayment": round(total_repayment, 2),
			"total_interest": round(total_interest, 2),
			"moratorium_tenure": 0,
			"company_accrual_configured": has_accrual_freq
		})
	except Exception as e:
		return error_response(f"Error calculating loan preview: {str(e)}", e)


@frappe.whitelist()
def create_loan_and_disburse(employee, amount, tenure_months, monthly_repayment_amount=None, loan_product=None, custom_moratorium=0, disbursement_date=None, disburse=1):
	"""
	Guided Loan Wizard Execution:
	Creates the Loan and, when asked, its Disbursement. All or nothing: if any step fails, neither
	document exists afterwards.
	"""
	disburse = safe_int(disburse, 1)
	access.require_lending("Loan")
	if disburse:
		access.require_lending("Loan Disbursement")
	try:
		emp_data = frappe.db.get_value("Employee", employee, ["name", "employee_name", "company", "status"], as_dict=True)
		if not emp_data:
			return error_response(f"Employee {employee} not found.")
		access.require_employees([emp_data.name], "Loan")
		if disburse:
			access.require_employees([emp_data.name], "Loan Disbursement")

		amt = safe_float(amount)
		tenure = safe_int(tenure_months, 12)
		moratorium = safe_int(custom_moratorium, 0)
		disb_date = getdate(disbursement_date) if disbursement_date else getdate(nowdate())
		if amt <= 0 or tenure <= 0:
			return error_response("Amount and tenure must be greater than zero.")
		if disb_date > getdate(nowdate()):
			return error_response("Disbursement date cannot be in the future.")
		if emp_data.status != "Active":
			return error_response(f"{emp_data.employee_name} is not an active employee.")

		loan_doc = _new_employee_loan(emp_data, amt, tenure, moratorium, monthly_repayment_amount, loan_product, disb_date)
		loan_doc.insert()
		loan_doc.submit()
		disbursement_name = _disburse(loan_doc, disb_date) if disburse else None
		frappe.db.commit()

		msg = f"Loan of ₹{amt:,.2f} {'disbursed' if disburse else 'sanctioned'} for {emp_data.employee_name}!"
		return success_response({
			"loan_name": loan_doc.name,
			"disbursement_name": disbursement_name,
			"employee": employee,
			"employee_name": emp_data.employee_name,
			"amount": amt,
			"tenure": tenure,
			"monthly_installment": loan_doc.monthly_repayment_amount,
			"moratorium": moratorium
		}, message=msg)
	except frappe.PermissionError:
		frappe.db.rollback()
		raise
	except Exception as e:
		# An error answer is committed like any other: undo the documents saved so far.
		frappe.db.rollback()
		return error_response(f"Nothing was saved. The loan could not be {'created and disbursed' if disburse else 'created'}: {_reason(e, 'unexpected error')}", e)


def _new_employee_loan(emp_data, amount, tenure, moratorium, monthly_repayment_amount, loan_product, date):
	"""An unsaved Loan. Accounts and interest come from the Loan Product, as in Lending."""
	company = emp_data.company
	loan_product = loan_product or frappe.db.get_value("Loan Product", {"company": company, "is_term_loan": 1, "disabled": 0})
	product = frappe.db.get_value("Loan Product", loan_product, ["company", "is_term_loan", "maximum_loan_amount"], as_dict=True) if loan_product else None
	if not product:
		frappe.throw(f"Create a term loan Loan Product for {company} first.")
	if product.company != company:
		frappe.throw(f"Loan Product {loan_product} belongs to {product.company}, the employee to {company}.")
	if not product.is_term_loan:
		frappe.throw(f"Loan Product {loan_product} is not a term loan, so it cannot be repaid from salary.")
	# Lending checks this only on a Loan Application.
	if safe_float(product.maximum_loan_amount) and amount > safe_float(product.maximum_loan_amount):
		frappe.throw(f"The maximum of Loan Product {loan_product} is {frappe.utils.fmt_money(product.maximum_loan_amount, currency=frappe.get_cached_value('Company', company, 'default_currency'))}.")
	loan = frappe.new_doc("Loan")
	loan.update({
		"applicant_type": "Employee",
		"applicant": emp_data.name,
		"company": company,
		"loan_product": loan_product,
		"loan_amount": amount,
		"repayment_periods": tenure,
		"monthly_repayment_amount": safe_float(monthly_repayment_amount) or round(amount / tenure, 2),
		"is_term_loan": 1,
		"repayment_start_date": frappe.utils.get_first_day(add_months(date, 1)),
		"moratorium_tenure": moratorium,
		"repay_from_salary": 1,
		"posting_date": date,
		# Lending leaves it empty on interest-free loans and then cannot book their penalties.
		"cost_center": frappe.get_cached_value("Company", company, "cost_center"),
	})
	return loan


def _disburse(loan, date):
	"""Disburse what is still open on the loan, with the permissions of the session user. Returns the
	name only after the disbursement, the loan and the ledger were read back."""
	paid = safe_float(frappe.db.get_value("Loan", loan.name, "disbursed_amount"))
	doc = frappe.new_doc("Loan Disbursement")
	doc.update({
		"against_loan": loan.name, "applicant_type": "Employee", "applicant": loan.applicant, "company": loan.company,
		"disbursed_amount": safe_float(loan.loan_amount) - paid, "disbursement_date": date,
	})
	doc.insert()
	doc.submit()
	booked = not cint(frappe.db.get_value("Company", loan.company, "enable_loan_accounting")) or frappe.db.exists(
		"GL Entry", {"voucher_type": "Loan Disbursement", "voucher_no": doc.name, "is_cancelled": 0})
	saved = frappe.db.get_value("Loan Disbursement", doc.name, "docstatus")
	status, total = frappe.db.get_value("Loan", loan.name, ["status", "disbursed_amount"])
	if saved != 1 or status not in ("Disbursed", "Active") or safe_float(total) <= paid or not booked:
		frappe.throw(f"The disbursement of loan {loan.name} was not completed by Lending or has no accounting entry.")
	return doc.name


@frappe.whitelist()
def disburse_loan(loan_name, disbursement_date=None):
	"""Disburse an already sanctioned loan."""
	access.require_lending("Loan Disbursement")
	loan_doc = access.require_loan("view_loans", loan_name)
	access.require_employees([loan_doc.applicant], "Loan Disbursement")
	try:
		if loan_doc.docstatus != 1 or loan_doc.status not in ["Sanctioned", "Partially Disbursed"]:
			return error_response(f"Loan {loan_name} is in '{loan_doc.status}' status. Only Sanctioned loans can be disbursed.")
		date = getdate(disbursement_date) if disbursement_date else getdate(nowdate())
		if date > getdate(nowdate()):
			return error_response("Disbursement date cannot be in the future.")
		name = _disburse(loan_doc, date)
		frappe.db.commit()
		return success_response({"disbursement_name": name}, message=f"Loan {loan_name} has been disbursed!")
	except frappe.PermissionError:
		frappe.db.rollback()
		raise
	except Exception as e:
		frappe.db.rollback()
		return error_response(f"Loan {loan_name} was not disbursed: {_reason(e, 'unexpected error')}", e)


@frappe.whitelist()
def get_payroll_progress(company):
	"""The background job of this company, and the reviewed period once it is done."""
	access.require("view")
	access.require_payroll("view", company)
	job = jobs.state(company)
	if not job:
		return success_response({"job": None})
	done = job["status"] == "done"
	return success_response({"job": job, "result": _run_result(company, job["start_date"], job["end_date"], job["outcome"]) if done else None})


@frappe.whitelist()
def cancel_payroll_job(company):
	"""Take back a background run that is still waiting for a worker."""
	access.require_payroll("prepare", company)
	return _correction(lambda: jobs.cancel(company), lambda _: "The waiting payroll run was cancelled. Nothing was changed.")


def _correction(change, message, overview=None):
	"""Run a change that is saved completely or not at all, and answer with the period as it is now."""
	try:
		result = change()
	except frappe.PermissionError:
		frappe.db.rollback()
		raise
	except Exception as e:
		frappe.db.rollback()
		return error_response(_reason(e, "Unexpected error. Nothing was changed."), e)
	return success_response(_overview(*overview) if overview else None, message=message(result))


@frappe.whitelist()
def exclude_employees(company, start_date, end_date, employees, reason, remarks=None, snapshot=None):
	"""Leave employees out of a payroll period. Their draft salary slips are cancelled and kept."""
	return _correction(
		lambda: corrections.exclude(company, start_date, end_date, employees, reason, remarks, snapshot),
		lambda names: f"{len(names)} employee(s) excluded from this payroll.", (company, start_date, end_date))


@frappe.whitelist(methods=["POST"])
def discard_old_payroll(company, start_date, end_date, snapshot=None):
	"""Cancel payroll of the period that was made outside HR Operations and never booked. It stays as a record."""
	return _correction(
		lambda: corrections.discard_old_payroll(company, start_date, end_date, snapshot),
		lambda slips: f"{len(slips)} old salary slip(s) discarded. You can prepare this payroll now.", (company, start_date, end_date))


@frappe.whitelist()
def reinclude_employee(company, start_date, end_date, employee, snapshot=None):
	return _correction(
		lambda: corrections.reinclude(company, start_date, end_date, employee, snapshot),
		lambda slip: f"Employee re-included with new draft salary slip {slip}." if slip else "Employee re-included.", (company, start_date, end_date))


@frappe.whitelist()
def recalculate_employee(company, start_date, end_date, employee, snapshot=None):
	return _correction(
		lambda: corrections.recalculate(company, start_date, end_date, employee, snapshot),
		lambda r: f"Recalculated. New draft salary slip {r[0]}." if r[1] else "Recalculated. The amounts are the same, the draft was kept.", (company, start_date, end_date))


@frappe.whitelist()
def calculate_pending_employee(company, start_date, end_date, employee):
	"""What a pending employee would be paid now. Saves nothing."""
	try:
		return success_response(review.breakdown(corrections.calculate(company, start_date, end_date, employee)))
	except frappe.PermissionError:
		raise
	except Exception as e:
		return error_response(_reason(e, "The employee could not be calculated."), e)
	finally:
		frappe.db.rollback()


@frappe.whitelist()
def get_salary_calculation(salary_slip):
	"""The lines of one salary slip, also of a cancelled one."""
	access.require("view")
	if not frappe.db.exists("Salary Slip", salary_slip):
		return error_response("Salary Slip not found.")
	slip = frappe.get_doc("Salary Slip", salary_slip)
	access.require_document("view", slip)
	return success_response(review.breakdown(slip))


@frappe.whitelist()
def get_exclusion_history(company, start_date, end_date, employee):
	access.require("view_exclusions")
	access.require_payroll("view", company)
	return success_response(exclusions.history(company, start_date, end_date, employee))


def _run_result(company, start_date, end_date, outcome=None):
	"""What the review screen shows. Always read back from the documents."""
	state, people = _period_overview(company, start_date, end_date)
	state["submission"] = preflight.availability(state, review.build(state, people))
	return {**state, "successful": state["rows"], "failed": [], "pending_count": len(people["pending"]), **(outcome or {})}


@frappe.whitelist()
def run_payroll_and_report(company, start_date, end_date, cost_center=None, eligibility_snapshot=None, acknowledged_excluded=None, employees=None):
	"""Create draft salary slips for every eligible employee without one, and return the period.

	With `employees`: a supplementary payroll for exactly these, after the main payroll is completed.
	Nothing is submitted and no loan record changes. See st_automation/payroll/drafts.py.
	"""
	_assert_hr_admin()
	if not company:
		return error_response("Company is required.")
	access.require_payroll("prepare", company)
	try:
		jobs.refuse_if_active(company)
		request = {"snapshot": eligibility_snapshot, "acknowledged_excluded": acknowledged_excluded, "cost_center": cost_center, "employees": employees}
		pending = drafts.plan(company, start_date, end_date, **request)[1]
		if jobs.needed(company, pending):
			job = jobs.start(company, start_date, end_date, **request)
			return success_response({"job": job}, message=f"Preparing {len(pending)} salary slips in the background.")
		outcome = drafts.generate(company, start_date, end_date, **request)
		result = _run_result(company, start_date, end_date, outcome)
		if not outcome["created"]:
			message = f"No new salary slips were needed. {result['draft_count']} draft and {result['submitted_count']} submitted salary slip(s) exist for this period."
		else:
			kind = "Supplementary draft payroll" if outcome["run_type"] == "Supplementary" else "Draft payroll"
			message = f"{kind} prepared: {outcome['created']} new salary slip(s) to review."
		if outcome["failed"]:
			message += f" {len(outcome['failed'])} employee(s) could not be calculated and have no salary slip."
		return success_response(result, message=message)
	except frappe.PermissionError:
		frappe.db.rollback()
		raise
	except Exception as e:
		frappe.db.rollback()
		return error_response(frappe.utils.strip_html(str(e)) or "Payroll could not be prepared.", e)


@frappe.whitelist()
def get_payroll_confirmation(payroll_entry_id):
	"""What the official submission of this run would do, what stands in its way, and the snapshot to confirm."""
	try:
		return success_response(preflight.confirmation(payroll_entry_id))
	except frappe.PermissionError:
		raise
	except Exception as e:
		return error_response(_reason(e, "The payroll could not be checked."), e)
	finally:
		frappe.db.rollback()


@frappe.whitelist()
def submit_payroll(payroll_entry_id, snapshot=None, confirmed=0):
	"""Official submission: salary slips, loan repayments and accounting together, or nothing.

	`snapshot` comes from `get_payroll_confirmation`. The amounts are never taken from the browser.
	See st_automation/payroll/submission.py.
	"""
	try:
		preflight.require(payroll_entry_id)
		if not cint(confirmed):
			frappe.throw("Confirm that you have reviewed the selected employees, deductions and net payable amount.")
		started = submission.start(payroll_entry_id, snapshot)
		if started["job"]:
			return success_response(started, message="The official submission runs in the background.")
		message = "This payroll was already submitted. Nothing was submitted again." if started.get("repeated") else "Payroll submitted successfully."
		return success_response(started, message=message)
	except frappe.PermissionError:
		frappe.db.rollback()
		raise
	except Exception as e:
		frappe.db.rollback()
		return error_response(_reason(e, "The payroll could not be submitted. See the submission history for the result."), e)


@frappe.whitelist()
def get_payroll_submission(submission_id):
	"""One submission with the documents it created."""
	access.require("view")
	if not frappe.db.exists("Payroll Submission", submission_id):
		return error_response("Payroll submission not found.")
	return success_response(submission.details(submission_id))


@frappe.whitelist()
def retry_payslip_emails(submission_id):
	"""Queue payslip emails that failed. Payroll and accounting are not touched."""
	access.require("submit")
	try:
		count = payslips.retry(submission_id)
	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.db.rollback()
		return error_response(_reason(e, "The payslip emails could not be queued."), e)
	return success_response(submission.details(submission_id), message=f"{count} payslip email(s) queued again.")


@frappe.whitelist()
def get_salary_slips_summary(company=None, month=None, year=None, employee=None):
	"""
	Returns paginated/filtered list of salary slips with PDF print URLs.
	"""
	is_hr_admin = access.can("view")
	filters = access.filters("Salary Slip", company) if is_hr_admin else []
	try:
		if employee:
			filters.append(["employee", "=", employee])

		today = getdate()
		m = int(month) if month else today.month
		y = int(year) if year else today.year
		# BUG-16: honour an explicit month/year; with neither, keep listing all periods.
		if month or year:
			start_date = getdate(f"{y}-{m:02d}-01")
			# overlap, not containment: a slip whose period straddles the month edge still belongs to it
			filters += [["start_date", "<=", get_last_day(start_date)], ["end_date", ">=", start_date]]

		# Role-based filtering: HR staff see everyone's slips, everyone else
		# only their own. This previously only recognized "HR Manager" —
		# inconsistent with this app's own broader `is_hr_admin` definition
		# (auth.py: System Manager / HR Manager / HR User / Payroll Manager),
		# so a real HR user with "HR User" (not "HR Manager") saw an empty
		# Salary Slips Hub despite 42 real, submitted slips existing.
		user = frappe.session.user
		if not is_hr_admin:
			filters.append(["docstatus", "=", 1])  # employees never see draft slips (BUG-16)
			emp_id = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
			if emp_id:
				filters.append(["employee", "=", emp_id])
			else:
				# No active employee linked to user, return empty list safely
				return success_response({
					"month": m,
					"year": y,
					"slips": [],
					"count": 0
				})

		slips = frappe.get_all(
			"Salary Slip",
			fields=[
				"name", "employee", "employee_name", "department", "designation",
				"start_date", "end_date", "gross_pay", "total_deduction", "net_pay", "currency",
				*(["total_loan_repayment"] if frappe.get_meta("Salary Slip").has_field("total_loan_repayment") else []),
				"docstatus", "posting_date"
			],
			filters=filters,
			order_by="start_date desc, employee_name asc",
			limit=200
		)

		import urllib.parse
		for s in slips:
			# HRMS keeps loan repayments apart. Shown as deductions, as in the payroll review.
			s["precision"] = frappe.get_precision("Salary Slip", "net_pay", currency=s.currency)
			s["total_deduction"] = round(safe_float(s.total_deduction) + safe_float(s.pop("total_loan_repayment", 0)), s["precision"])
			safe_name = urllib.parse.quote(s.name)
			s["pdf_url"] = f"/printview?doctype=Salary+Slip&name={safe_name}"

		return success_response({
			"month": m,
			"year": y,
			"slips": slips,
			"count": len(slips)
		})
	except Exception as e:
		return error_response("Error loading salary slips", e)

@frappe.whitelist()
def get_salary_structures(company=None):
	"""
	Returns all active (submitted) Salary Structures.
	Company filter is optional — always falls back to all structures
	so the dropdown is never empty due to a company name mismatch.
	"""
	access.require("view")
	anywhere = access.filters("Salary Structure")
	active = [["is_active", "=", "Yes"], ["docstatus", "=", 1]]
	structures = []
	# The company first, then every company the user may see, then drafts too.
	for filters in (
		[*active, *access.filters("Salary Structure", company)],
		[*active, *anywhere],
		anywhere,
	):
		structures = frappe.get_all("Salary Structure", filters=filters, fields=["name", "company"], order_by="name asc")
		if structures:
			break

	return success_response(structures)


def _repayment_schedules(loans):
	"""{loan: instalments of its newest submitted schedule, each with is_paid}. Check access to the loans first."""
	if not loans:
		return {}
	# Money that comes in early gets a demand of its own amount, so compare with the instalment.
	paid = {(loan, getdate(date)): safe_float(amount) for loan, date, amount in frappe.db.sql(
		"""select loan, demand_date, sum(demand_amount - outstanding_amount) from `tabLoan Demand`
		where loan in %s and docstatus = 1 and demand_type = 'EMI' group by loan, demand_date""", (tuple(loans),))}
	newest = {s.loan: s.name for s in frappe.get_all(
		"Loan Repayment Schedule", filters={"loan": ["in", loans], "docstatus": 1}, fields=["name", "loan"], order_by="creation", limit_page_length=0)}
	rows = {}
	for row in frappe.get_all("Repayment Schedule", filters={"parent": ["in", list(newest.values()) or [""]]},
			fields=["parent", "payment_date", "total_payment"], order_by="idx", limit_page_length=0):
		rows.setdefault(row.pop("parent"), []).append(row)
	return {loan: [
		frappe._dict(row, is_paid=paid.get((loan, getdate(row.payment_date)), 0) >= safe_float(row.total_payment) - 0.05) for row in rows.get(name, [])
	] for loan, name in newest.items()}


@frappe.whitelist()
def get_active_loans(company=None):
	"""
	Returns recent Loan records so the Loans & Advances page can actually
	show what's been disbursed — it previously never queried loans at all
	and just showed a static "get started" card permanently, even with real
	disbursed loans already in the system.
	"""
	access.require("view_loans")
	if not frappe.db.exists("DocType", "Loan"):
		return success_response([])

	# Fetch both Sanctioned (0) and Disbursed (1) loans if they are not Cancelled (2).
	# Wait, loans in Draft are 0, Sanctioned are submitted (1), and Disbursed is just status.
	# The user might have skipped disbursement, meaning it's "Sanctioned".
	# Since it's submitted, docstatus is 1.
	loans = _employee_loans(
		company,
		fields=[
			"name", "applicant", "applicant_name", "loan_amount",
			"monthly_repayment_amount", "status", "posting_date",
			"disbursement_date", "repayment_periods", "repayment_start_date"
		],
	)

	missing_names = {l.applicant for l in loans if l.applicant and not l.applicant_name}
	if missing_names:
		employee_names = frappe.get_all(
			"Employee",
			filters={"name": ["in", list(missing_names)]},
			fields=["name", "employee_name"],
		)
		name_by_employee = {e.name: e.employee_name for e in employee_names}
		for l in loans:
			if not l.applicant_name:
				l.applicant_name = name_by_employee.get(l.applicant)

	# The oldest unpaid instalment, also when it is overdue.
	schedules = _repayment_schedules([l.name for l in loans if l.status != "Closed"])
	for l in loans:
		l.next_repayment_date = next((row.payment_date for row in schedules.get(l.name, []) if not row.is_paid), None)

	return success_response(loans)


@frappe.whitelist()
def get_loan_details(loan_name):
	"""What the loan window shows of one employee loan. Never the complete Loan document."""
	loan = access.require_loan("view_loans", loan_name)
	try:
		from lending.loan_management.doctype.loan_repayment.loan_repayment import get_pending_principal_amount

		return success_response({
			**{f: loan.get(f) for f in (
				"name", "applicant", "status", "loan_amount", "monthly_repayment_amount", "total_amount_paid",
				"posting_date", "disbursement_date", "repayment_periods",
			)},
			"applicant_name": loan.applicant_name or frappe.db.get_value("Employee", loan.applicant, "employee_name"),
			"outstanding_principal": get_pending_principal_amount(loan) if loan.docstatus == 1 else None,
			"repayment_schedule": _repayment_schedules([loan.name]).get(loan.name, []),
		})
	except Exception as e:
		return error_response("Error fetching loan details", e)


@frappe.whitelist()
def get_salary_slip_print_html(salary_slip):
	"""
	Returns rendered standard Frappe Print HTML for a salary slip.
	Used by frontend to trigger direct print or PDF save via browser engine,
	preventing 0-byte corrupt files when system wkhtmltopdf is missing.
	"""
	try:
		if not frappe.db.exists("Salary Slip", salary_slip):
			return error_response("Salary Slip not found.")
		
		if access.can("view"):
			slip_doc = frappe.get_doc("Salary Slip", salary_slip)
			access.require_document("view", slip_doc)
		else:
			slip_doc = frappe.get_doc("Salary Slip", salary_slip)
			emp = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")
			if slip_doc.employee != emp or slip_doc.docstatus != 1:
				return error_response("Not permitted to view this Salary Slip.")
		# Frappe's print check reads ignore_print_permissions, not ignore_permissions (RT3-02).
		# Access was already decided above: staff see any slip, others only their own submitted one.
		prev_ignore = getattr(frappe.flags, "ignore_print_permissions", False)
		frappe.flags.ignore_print_permissions = True
		try:
			html = frappe.get_print("Salary Slip", salary_slip, doc=slip_doc)
		finally:
			frappe.flags.ignore_print_permissions = prev_ignore
		
		return success_response({
			"html": html,
			"employee_name": slip_doc.employee_name,
			"employee": slip_doc.employee,
			"name": slip_doc.name,
			"posting_date": slip_doc.posting_date,
			"start_date": slip_doc.start_date,
			"end_date": slip_doc.end_date
		})
	except Exception as e:
		return error_response(f"Failed to render Salary Slip: {str(e) or type(e).__name__}", e)


@frappe.whitelist()
def get_recent_salary_structure_assignments(company=None):
	"""
	Returns recently assigned Salary Structures — like `get_active_loans`,
	this page had a way to *create* an assignment (the modal) but nothing
	anywhere showed what had actually been assigned, so there was no way to
	confirm an assignment worked short of running payroll and hoping.
	"""
	access.require("view")
	filters = [["docstatus", "=", 1], *access.filters("Salary Structure Assignment", company)]
	rows = frappe.get_all(
		"Salary Structure Assignment",
		filters=filters,
		fields=["name", "employee", "employee_name", "salary_structure", "base", "from_date", "creation"],
		order_by="creation desc",
		limit_page_length=10,
	)
	return success_response(rows)


@frappe.whitelist()
def get_active_employees(company=None):
	"""
	Returns a list of all active employees.
	Safe alternative to frappe.client.get_list for React components.
	"""
	access.require("view")
	filters = [["status", "=", "Active"], *access.filters("Employee", company)]
	# Status can still read Active after a relieving date was set; anyone already relieved must not be offered.
	employees = frappe.get_all(
		"Employee", 
		filters=filters,
		or_filters=[["relieving_date", "is", "not set"], ["relieving_date", ">=", nowdate()]],
		fields=["name", "employee_name"],
		order_by="employee_name asc"
	)
	return success_response(employees)


@frappe.whitelist()
def assign_salary_structure(employee, salary_structure, from_date, company, base=None):
	"""
	Quickly assigns a salary structure to an employee.

	`base` is required, not optional — this system's salary components
	compute their formulas off it, and every existing assignment made
	before this field existed in the form has `base = 0.0` (confirmed via
	direct query), meaning every payslip for those employees computes to
	₹0.00. Silently defaulting to 0 here would just keep creating more of
	the same broken assignments.
	"""
	_assert_employee_access([employee], "Salary Structure Assignment")
	if company:
		access.require_company(company, "Salary Structure", "Salary Structure Assignment")
	try:
		if not employee or not salary_structure or not from_date or not company:
			return error_response("Missing required fields")

		base_amount = safe_float(base)
		if base_amount <= 0:
			return error_response("Base salary is required and must be greater than zero.")

		assignment = frappe.new_doc("Salary Structure Assignment")
		assignment.employee = employee
		assignment.salary_structure = salary_structure
		assignment.from_date = from_date
		assignment.company = company
		assignment.base = base_amount
		assignment.flags.ignore_permissions = True
		assignment.insert(ignore_permissions=True)
		assignment.submit()
		
		frappe.db.commit()
		# BUG-24: `base` only feeds formulas. If every row of the structure is a fixed amount,
		# the pay will follow those rows, not the base just entered. Say so.
		note = ""
		rows = frappe.get_all("Salary Detail", filters={"parent": salary_structure, "parentfield": "earnings"}, fields=["amount", "amount_based_on_formula"])
		if rows and not any(r.amount_based_on_formula for r in rows):
			note = " Note: this structure uses fixed amounts, so the base salary you entered will not change the pay."
		return success_response({"name": assignment.name, "base_ignored": bool(note)}, message="Salary Structure assigned successfully!" + note)
	except Exception as e:
		return error_response(f"Failed to assign Salary Structure: {str(e)}", e)
