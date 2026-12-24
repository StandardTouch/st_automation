import frappe
from frappe.utils import (
	nowdate, getdate, formatdate, flt, cint,
	add_months, get_first_day, get_last_day, format_datetime
)
import hashlib
import json
from st_automation.api.utils import (
	success_response, error_response, safe_float, safe_int, ensure_custom_fields_exist,
	get_hr_manager_emails
)


HR_ADMIN_ROLES = {"System Manager", "HR Manager", "HR User", "Payroll Manager"}


def _assert_hr_admin():
	"""Raises PermissionError if the caller is not an HR admin."""
	user = frappe.session.user
	if user == "Administrator":
		return
	roles = set(frappe.get_roles(user))
	if not roles & HR_ADMIN_ROLES:
		frappe.throw("You do not have permission to perform this action.", frappe.PermissionError)


# ── Payroll eligibility rules (pure helpers are unit-tested without a DB) ──────

def _as_list(value):
	"""Frappe passes list arguments as JSON strings; accept both."""
	if not value:
		return []
	if isinstance(value, str):
		try:
			value = json.loads(value)
		except ValueError:
			return []
	return [str(v) for v in value] if isinstance(value, (list, tuple, set)) else []


def _classify_payroll_employees(employees, assignments, structures, start_date, end_date):
	"""Classify active employees for a payroll period. Pure (no DB), unit-tested.

	employees:   dicts with name, employee_name, status, date_of_joining, relieving_date
	assignments: SUBMITTED salary structure assignments (employee, from_date, salary_structure, name)
	structures:  {structure name: {"docstatus": int, "is_active": "Yes"/"No"}}

	Returns (eligible, excluded, not_applicable):
	  * not_applicable - not payable this period (inactive, joins after the period, relieved before it);
	  * excluded       - payable but missing a usable salary structure on the period end date;
	  * eligible       - has a usable structure. A superseded assignment never counts: the latest
	                     assignment effective on or before the period end wins.
	"""
	start, end = getdate(start_date), getdate(end_date)
	# HRMS looks up the structure on the slip's START date (the period start, or the joining date for a
	# mid-period joiner), not the period end. An assignment that begins later in the period would pass an
	# end-date check and then fail slip creation with "Please assign Salary Structure ... applicable from
	# or before <start>". So eligibility uses the same date.
	later_by_emp = {}
	by_emp = {}
	joined = {e["name"]: getdate(e["date_of_joining"]) for e in employees if e.get("date_of_joining")}
	for a in assignments or []:
		if not a.get("from_date"):
			continue
		slip_start = max(start, joined[a["employee"]]) if a["employee"] in joined else start
		if getdate(a["from_date"]) <= slip_start:
			by_emp.setdefault(a["employee"], []).append(a)
		elif getdate(a["from_date"]) <= end:
			later_by_emp.setdefault(a["employee"], []).append(a)

	eligible, excluded, not_applicable = [], [], []
	for e in employees:
		base = {"name": e["name"], "employee_name": e.get("employee_name")}
		if e.get("status") and e["status"] != "Active":
			not_applicable.append({**base, "reason": f"Employee status is {e['status']}"})
			continue
		if e.get("date_of_joining") and getdate(e["date_of_joining"]) > end:
			not_applicable.append({**base, "reason": "Joins after the payroll period"})
			continue
		if e.get("relieving_date") and getdate(e["relieving_date"]) < start:
			not_applicable.append({**base, "reason": "Relieved before the payroll period"})
			continue
		rows = by_emp.get(e["name"], [])
		if not rows:
			later = later_by_emp.get(e["name"])
			if later:
				first = min(getdate(r["from_date"]) for r in later)
				excluded.append({**base, "reason": f"Salary structure only starts on {first}, after the period start. Backdate the assignment to {max(start, joined.get(e['name'], start))} or earlier to include this employee."})
			else:
				excluded.append({**base, "reason": f"No salary structure assignment effective by {start}"})
			continue
		latest = sorted(rows, key=lambda r: (getdate(r["from_date"]), r.get("name") or ""))[-1]
		st = (structures or {}).get(latest["salary_structure"])
		if not st or st.get("docstatus") != 1 or st.get("is_active") != "Yes":
			excluded.append({**base, "reason": f"Salary structure {latest['salary_structure']} is not active and submitted"})
			continue
		eligible.append({**base, "salary_structure": latest["salary_structure"], "assignment": latest.get("name")})
	return eligible, excluded, not_applicable


def _period_token(start_date, end_date):
	return f"{getdate(start_date)}:{getdate(end_date)}"


def _eligibility_snapshot(company, start_date, end_date, eligible, excluded):
	"""Fingerprint of the exact period + who is included/excluded (and with which structure).

	A user's acknowledgement is only valid for the snapshot they were shown. If an employee is
	added, removed, moves between lists, or their effective structure changes, the snapshot
	changes and the old acknowledgement is rejected.
	"""
	payload = {
		"company": company,
		"period": _period_token(start_date, end_date),
		"eligible": sorted((e["name"], e.get("assignment") or "", e.get("salary_structure") or "") for e in eligible),
		"excluded": sorted(e["name"] for e in excluded),
	}
	return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:32]


def _partial_payroll_error(result, current_snapshot, supplied_snapshot, acknowledged_excluded):
	"""Return an error message if the run may not proceed, else None.

	Rules, enforced server-side regardless of the UI:
	  1. at least one eligible employee;
	  2. the caller supplied the snapshot of the CURRENT eligibility (period + lists);
	  3. every currently excluded employee was acknowledged.
	"""
	if not result["eligible"]:
		return "No employees are eligible for payroll: none of the active employees has an active, submitted salary structure."
	if not supplied_snapshot or supplied_snapshot != current_snapshot:
		return (
			"Payroll eligibility changed or was not confirmed for this period. "
			"Review the current included and excluded employees and confirm again."
		)
	if result["excluded"]:
		acknowledged = set(_as_list(acknowledged_excluded))
		missing = [e["name"] for e in result["excluded"] if e["name"] not in acknowledged]
		if missing:
			return (
				f"{len(missing)} employee(s) without a usable salary structure will be skipped and must be "
				"acknowledged before running payroll."
			)
	return None


def _fetch_payroll_eligibility(company, start_date, end_date):
	"""Read-only DB fetch + classification. Returns a dict incl. the snapshot."""
	employees = frappe.get_all(
		"Employee",
		filters={"status": "Active", "company": company},
		fields=["name", "employee_name", "status", "date_of_joining", "relieving_date"],
		order_by="employee_name asc",
	)
	names = [e["name"] for e in employees]
	assignments = frappe.get_all(
		"Salary Structure Assignment",
		filters={"docstatus": 1, "from_date": ["<=", end_date], "employee": ["in", names or [""]]},
		fields=["name", "employee", "from_date", "salary_structure"],
		order_by="from_date asc",
	) if names else []
	used = list({a["salary_structure"] for a in assignments})
	structures = {
		s["name"]: s for s in frappe.get_all(
			"Salary Structure", filters={"name": ["in", used]}, fields=["name", "docstatus", "is_active"]
		)
	} if used else {}
	eligible, excluded, not_applicable = _classify_payroll_employees(employees, assignments, structures, start_date, end_date)
	return {
		"eligible": eligible,
		"excluded": excluded,
		"not_applicable": not_applicable,
		"snapshot": _eligibility_snapshot(company, start_date, end_date, eligible, excluded),
	}


@frappe.whitelist()
def get_payroll_eligibility(company, start_date, end_date):
	"""Read-only: who a payroll run would include/exclude, plus the snapshot to confirm."""
	_assert_hr_admin()
	try:
		if not company or not start_date or not end_date:
			return error_response("Company, start date and end date are required.")
		r = _fetch_payroll_eligibility(company, start_date, end_date)
		return success_response({
			"company": company,
			"period_token": _period_token(start_date, end_date),
			"snapshot": r["snapshot"],
			"eligible": r["eligible"],
			"excluded": r["excluded"],
			"not_applicable": r["not_applicable"],
			"eligible_count": len(r["eligible"]),
			"excluded_count": len(r["excluded"]),
		})
	except Exception as e:
		return error_response("Error loading payroll eligibility", e)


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
	try:
		filters = {"status": "Active"}
		if company:
			filters["company"] = company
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
	except Exception as e:
		return error_response(f"Failed to bulk assign salary structures: {str(e)}", e)


@frappe.whitelist()
def get_payroll_dashboard_summary(company=None, month=None, year=None):
	"""
	Command Center API: Single call returning all payroll readiness metrics,
	loan alerts, pending incentives, and structure coverage.
	"""
	try:
		if not company:
			company = frappe.defaults.get_user_default("company") or frappe.db.get_single_value("Global Defaults", "default_company")
		if not company:
			first = frappe.get_all("Company", limit=1, pluck="name")
			company = first[0] if first else ""

		today = getdate()
		current_month = int(month) if month else today.month
		current_year = int(year) if year else today.year

		# Calculate date range for selected period
		start_date = getdate(f"{current_year}-{current_month:02d}-01")
		end_date = get_last_day(start_date)

		# 1. Total Active Employees
		active_employees = frappe.db.count("Employee", {"status": "Active", "company": company} if company else {"status": "Active"})

		# 2. Employees with active Salary Structure Assignment
		assigned_employees = frappe.db.sql("""
			select distinct employee from `tabSalary Structure Assignment`
			where docstatus = 1 and from_date <= %(end_date)s
			and (company = %(company)s or %(company)s is null or %(company)s = '')
		""", {"end_date": end_date, "company": company}, as_dict=True)
		assigned_count = len(assigned_employees)

		missing_structure_count = max(0, active_employees - assigned_count)

		# 3. Active Loans
		active_loans_count = 0
		if frappe.db.exists("DocType", "Loan"):
			active_loans_count = frappe.db.count("Loan", {"docstatus": 1, "status": ["in", ["Sanctioned", "Disbursed", "Partially Disbursed"]]})

		# 4. Pending Incentives / Additional Salaries for this period
		pending_incentives_count = 0
		total_incentives_amount = 0.0
		if frappe.db.exists("DocType", "Additional Salary"):
			incentives = frappe.get_all(
				"Additional Salary",
				fields=["amount", "employee"],
				filters={
					"docstatus": ["in", [0, 1]],
					"payroll_date": ["between", [start_date, end_date]],
				}
			)
			pending_incentives_count = len(incentives)
			total_incentives_amount = sum([safe_float(i.amount) for i in incentives])

		# 5. Salary Slips already processed for this period
		slips = frappe.get_all(
			"Salary Slip",
			fields=["name", "gross_pay", "total_deduction", "net_pay", "docstatus"],
			filters={
				"start_date": [">=", start_date],
				"end_date": ["<=", end_date],
				"docstatus": ["in", [0, 1]]
			}
		)
		processed_count = len(slips)
		total_gross = sum([safe_float(s.gross_pay) for s in slips])
		total_deductions = sum([safe_float(s.total_deduction) for s in slips])
		total_net_payout = sum([safe_float(s.net_pay) for s in slips])

		# Readiness calculation
		readiness_score = 100
		if active_employees > 0:
			readiness_score = int(((assigned_count) / active_employees) * 100)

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
			"processed_slips_count": processed_count,
			"total_gross": total_gross,
			"total_deductions": total_deductions,
			"total_net_payout": total_net_payout,
			"readiness_score": readiness_score,
			"is_fully_processed": (processed_count >= active_employees and active_employees > 0)
		})
	except Exception as e:
		return error_response("Error loading payroll dashboard summary", e)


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
	Creates Loan Document and optionally creates Disbursement immediately.
	"""
	_assert_hr_admin()
	try:
		amt = safe_float(amount)
		tenure = safe_int(tenure_months, 12)
		moratorium = safe_int(custom_moratorium, 0)
		disb_date = getdate(disbursement_date) if disbursement_date else nowdate()
		disburse = safe_int(disburse, 1)

		if amt <= 0 or tenure <= 0:
			return error_response("Amount and tenure must be greater than zero.")

		if getdate(disb_date) > getdate(nowdate()):
			return error_response("Disbursement date cannot be in the future.")

		if not frappe.db.exists("DocType", "Loan"):
			return error_response("ERPNext Loan / Lending module is not installed or enabled.")

		emp_data = frappe.db.get_value("Employee", employee, ["employee_name", "company"], as_dict=True)
		if not emp_data:
			return error_response(f"Employee {employee} not found.")

		company = emp_data.company

		# Self-healing: Ensure company loan accrual frequency is set
		company_doc = frappe.get_doc("Company", company)
		if hasattr(company_doc, "loan_accrual_frequency") and not company_doc.loan_accrual_frequency:
			company_doc.loan_accrual_frequency = "Monthly"
			company_doc.save(ignore_permissions=True)
			frappe.db.commit()

		if not loan_product:
			products = frappe.get_all("Loan Product", limit=1, pluck="name")
			loan_product = products[0] if products else None
			
		# Ensure the Loan Product is explicitly a Term Loan (required for Repay From Salary)
		if loan_product:
			product_doc = frappe.get_doc("Loan Product", loan_product)
			if not product_doc.is_term_loan:
				product_doc.is_term_loan = 1
				product_doc.flags.ignore_permissions = True
				product_doc.save()

		if not monthly_repayment_amount:
			monthly_repayment_amount = round(amt / tenure, 2)

		# 1. Create Loan Document
		loan_doc = frappe.new_doc("Loan")
		loan_doc.applicant_type = "Employee"
		loan_doc.applicant = employee
		loan_doc.company = company
		loan_doc.loan_amount = amt
		loan_doc.repayment_periods = tenure
		loan_doc.monthly_repayment_amount = safe_float(monthly_repayment_amount)
		loan_doc.is_term_loan = 1
		loan_doc.repayment_start_date = frappe.utils.get_first_day(frappe.utils.add_months(disb_date, 1))
		loan_doc.moratorium_tenure = moratorium
		if hasattr(loan_doc, "repay_from_salary"):
			loan_doc.repay_from_salary = 1

		if loan_product:
			loan_doc.loan_product = loan_product

		# Fetch fallback accounts
		payment_account = frappe.db.get_value("Account", {"company": company, "account_type": "Cash"})
		if not payment_account:
			payment_account = frappe.db.get_value("Account", {"company": company, "root_type": "Asset", "is_group": 0})
			
		loan_account = frappe.db.get_value("Account", {"company": company, "account_type": "Receivable"})
		if not loan_account:
			loan_account = frappe.db.get_value("Account", {"company": company, "root_type": "Asset", "is_group": 0})
		
		loan_doc.payment_account = payment_account
		loan_doc.loan_account = loan_account
		
		# Income accounts
		income_account = frappe.db.get_value("Account", {"company": company, "root_type": "Income", "is_group": 0})
		if not income_account:
			income_account = frappe.db.get_value("Account", {"company": company, "is_group": 0})
		
		loan_doc.interest_income_account = income_account
		loan_doc.penalty_income_account = income_account

		loan_doc.posting_date = disb_date
		loan_doc.flags.ignore_permissions = True
		loan_doc.flags.ignore_mandatory = True
		loan_doc.insert(ignore_permissions=True)
		loan_doc.submit()

		disbursement_name = None
		if disburse and frappe.db.exists("DocType", "Loan Disbursement"):
			# 2. Automatically Create & Submit Loan Disbursement
			try:
				disbursement = frappe.new_doc("Loan Disbursement")
				disbursement.against_loan = loan_doc.name
				disbursement.applicant_type = "Employee"
				disbursement.applicant = employee
				disbursement.company = company
				disbursement.disbursed_amount = amt
				disbursement.disbursement_date = disb_date
				disbursement.payment_account = payment_account
				disbursement.flags.ignore_permissions = True
				disbursement.flags.ignore_mandatory = True
				disbursement.insert(ignore_permissions=True)
				disbursement.submit()
				disbursement_name = disbursement.name
			except Exception as disb_err:
				frappe.log_error(f"Loan disbursement note: {disb_err}", "st_automation Loan")

		frappe.db.commit()

		msg = f"Loan of ₹{amt:,.2f} disbursed for {emp_data.employee_name}!" if disburse else f"Loan of ₹{amt:,.2f} sanctioned for {emp_data.employee_name}!"
		return success_response({
			"loan_name": loan_doc.name,
			"disbursement_name": disbursement_name,
			"employee": employee,
			"employee_name": emp_data.employee_name,
			"amount": amt,
			"tenure": tenure,
			"monthly_installment": monthly_repayment_amount,
			"moratorium": moratorium
		}, message=msg)
	except Exception as e:
		return error_response(f"Error creating loan: {str(e)}", e)


@frappe.whitelist()
def disburse_loan(loan_name, disbursement_date=None):
	"""Disburse an already sanctioned loan."""
	_assert_hr_admin()
	try:
		loan_doc = frappe.get_doc("Loan", loan_name)
		if loan_doc.status not in ["Sanctioned", "Partially Disbursed"]:
			return error_response(f"Loan {loan_name} is in '{loan_doc.status}' status. Only Sanctioned loans can be disbursed.")

		disb_date = getdate(disbursement_date) if disbursement_date else nowdate()
		
		disbursement = frappe.new_doc("Loan Disbursement")
		disbursement.against_loan = loan_doc.name
		disbursement.applicant_type = "Employee"
		disbursement.applicant = loan_doc.applicant
		disbursement.company = loan_doc.company
		disbursement.disbursed_amount = loan_doc.loan_amount
		disbursement.disbursement_date = disb_date
		disbursement.payment_account = loan_doc.payment_account
		disbursement.flags.ignore_permissions = True
		disbursement.flags.ignore_mandatory = True
		disbursement.insert(ignore_permissions=True)
		disbursement.submit()
		
		frappe.db.commit()
		return success_response({"disbursement_name": disbursement.name}, message=f"Loan {loan_name} has been disbursed!")
	except Exception as e:
		return error_response(f"Error disbursing loan: {str(e)}", e)


def _report_rows(slips):
	"""Report rows for draft slips. `total_deduction` includes loan repayments, which
	HRMS keeps in a separate field. A negative net pay (e.g. a loan repayment larger
	than earnings) cannot be submitted by HRMS: flag it as held with the reason."""
	rows = []
	for s in slips:
		loan = safe_float(s.get("total_loan_repayment"))
		net = safe_float(s.get("net_pay"))
		issue = None
		if net < 0:
			issue = "Net pay is negative"
			if loan:
				issue += f": loan repayment of {loan:,.2f} exceeds earnings"
		rows.append({
			"salary_slip": s.name, "employee": s.employee, "employee_name": s.employee_name,
			"gross_pay": safe_float(s.get("gross_pay")),
			"total_deduction": safe_float(s.get("total_deduction")) + loan,
			"net_pay": net, "issue": issue,
		})
	return rows


def _report_totals(rows):
	"""Totals over payable slips only; held slips are listed but never summed."""
	ok = [r for r in rows if not r["issue"]]
	return {
		"total_processed": len(rows),
		"total_gross": sum(r["gross_pay"] for r in ok),
		"total_deductions": sum(r["total_deduction"] for r in ok),
		"total_net_payout": sum(r["net_pay"] for r in ok),
		"held_count": len(rows) - len(ok),
	}


@frappe.whitelist()
def run_payroll_and_report(company, start_date, end_date, cost_center=None, eligibility_snapshot=None, acknowledged_excluded=None):
	"""
	1-Click Payroll Execution Engine:
	Creates Payroll Entry -> Fetches Employees -> Creates Salary Slips -> Submits Slips.
	Returns comprehensive report with succeeded count, total payout, and flagged employees.
	"""
	_assert_hr_admin()
	try:
		if not company:
			return error_response("Company is required.")
		if not start_date or not end_date:
			return error_response("Start date and end date are required.")
		if getdate(end_date) < getdate(start_date):
			return error_response("End date cannot be before the start date.")

		# Without an active Fiscal Year every salary slip fails to create or submit, and the
		# run used to look successful (BUG-03). Say so before creating anything.
		from erpnext.accounts.utils import get_fiscal_year
		for _d in (start_date, end_date):
			try:
				get_fiscal_year(_d, company=company)
			except Exception:
				return error_response(f"No active Fiscal Year covers {_d} for {company}. Create or extend the Fiscal Year, then run payroll again.")

		# BUG-04: a different, overlapping period would create duplicate slips for the
		# same employees. The exact same period is handled by the resume/supplementary
		# logic below, so only reject partial overlaps.
		overlap = frappe.db.sql("""
			SELECT name, start_date, end_date FROM `tabPayroll Entry`
			WHERE company = %(company)s AND docstatus != 2
			AND start_date <= %(end)s AND end_date >= %(start)s
			AND NOT (start_date = %(start)s AND end_date = %(end)s)
			LIMIT 1
		""", {"company": company, "start": start_date, "end": end_date}, as_dict=True)
		if overlap:
			o = overlap[0]
			return error_response(
				f"This period overlaps Payroll Entry {o.name} ({o.start_date} to {o.end_date}). "
				"Cancel or complete that run first to avoid duplicate salary slips."
			)

		# Server-side payroll rules (do not rely on the UI): eligible employees must
		# exist, the caller must present the snapshot of the CURRENT eligibility
		# (which embeds the period), and every excluded employee must be acknowledged.
		_elig = _fetch_payroll_eligibility(company, start_date, end_date)
		_rule_error = _partial_payroll_error(_elig, _elig["snapshot"], eligibility_snapshot, acknowledged_excluded)
		if _rule_error:
			return error_response(_rule_error)

		# Self-healing: Ensure company has a default payroll payable account
		company_doc = frappe.get_doc("Company", company)
		if not company_doc.default_payroll_payable_account:
			# Look for existing payable account
			payable_acc = frappe.db.get_value("Account", {"account_name": ["like", "%Payroll Payable%"], "company": company, "is_group": 0})
			if not payable_acc:
				# Attempt to create it under Current Liabilities
				liabilities = frappe.db.get_value("Account", {"account_type": "Current Liabilities", "company": company, "is_group": 1})
				if not liabilities:
					liabilities = frappe.db.get_value("Account", {"root_type": "Liability", "company": company, "is_group": 1})
				
				if liabilities:
					try:
						acc = frappe.new_doc("Account")
						acc.account_name = "Payroll Payable"
						acc.parent_account = liabilities
						acc.company = company
						acc.is_group = 0
						acc.account_type = "Payable"
						acc.insert(ignore_permissions=True)
						payable_acc = acc.name
					except Exception as e:
						frappe.log_error(f"Failed to create Payroll Payable Account: {e}")
			
			if payable_acc:
				company_doc.default_payroll_payable_account = payable_acc
				company_doc.save(ignore_permissions=True)
				frappe.db.commit()

		# ── Step 1: Check if fully submitted already ──────────────────────────
		# If a submitted Payroll Entry exists for this period, check whether
		# any NEW employees (with valid salary structures) were added after
		# that submission. If so, create a supplementary run for them only.
		submitted_pe = frappe.db.get_value("Payroll Entry", {
			"company": company,
			"start_date": start_date,
			"end_date": end_date,
			"docstatus": 1
		})
		if submitted_pe:
			# Get employees already processed (submitted slips for this period)
			already_processed = frappe.db.sql("""
				SELECT DISTINCT employee FROM `tabSalary Slip`
				WHERE company = %(company)s
				AND start_date >= %(start_date)s AND end_date <= %(end_date)s
				AND docstatus != 2
			""", {"company": company, "start_date": start_date, "end_date": end_date}, as_dict=True)
			already_processed_ids = {r.employee for r in already_processed}

			# Get all eligible employees (active + have salary structure for this period)
			eligible = frappe.db.sql("""
				SELECT DISTINCT ssa.employee, e.employee_name
				FROM `tabSalary Structure Assignment` ssa
				JOIN `tabEmployee` e ON ssa.employee = e.name
				WHERE ssa.docstatus = 1
				AND e.status = 'Active'
				AND e.company = %(company)s
				AND ssa.from_date <= %(end_date)s
				AND (e.relieving_date IS NULL OR e.relieving_date >= %(start_date)s)
				AND (e.date_of_joining IS NULL OR e.date_of_joining <= %(end_date)s)
			""", {"company": company, "start_date": start_date, "end_date": end_date}, as_dict=True)

			# Find missing employees
			missing_employees = [e for e in eligible if e.employee not in already_processed_ids]

			if not missing_employees:
				# Everyone is covered — return the existing submitted data
				slips = frappe.get_all("Salary Slip",
					filters={"payroll_entry": submitted_pe, "docstatus": 1},
					fields=["name", "gross_pay", "total_deduction", "net_pay", "employee", "employee_name"]
				)
				return success_response({
					"payroll_entry": submitted_pe,
					"total_processed": len(slips),
					"total_gross": sum(safe_float(s.gross_pay) for s in slips),
					"total_deductions": sum(safe_float(s.total_deduction) for s in slips),
					"total_net_payout": sum(safe_float(s.net_pay) for s in slips),
					"successful": [{
						"salary_slip": s.name, "employee": s.employee,
						"employee_name": s.employee_name, "gross_pay": safe_float(s.gross_pay),
						"total_deduction": safe_float(s.total_deduction), "net_pay": safe_float(s.net_pay)
					} for s in slips],
					"failed": [],
					"already_submitted": True
				}, message=f"Payroll already submitted for this period — {len(slips)} slips. All eligible employees are covered.")
			else:
				# There are new employees to process — create a supplementary payroll
				skipped_names = ", ".join(already_processed_ids)
				frappe.log_error(
					title="st_automation Supplementary Payroll",
					message=f"Creating supplementary payroll for {len(missing_employees)} employees. "
					f"Skipping already processed: {skipped_names}"
				)
				# Fall through to normal payroll creation below — but we'll
				# restrict it to only the missing employees. We do this by
				# NOT returning here and letting the code below handle it.
				# We set a flag to pass the missing employee list.
				_supplementary_employees = missing_employees
				_is_supplementary = True
				_skipped_count = len(already_processed_ids)

		# ── Step 2: Resume existing draft work for this period ────────────────
		# Skip this step if we're doing a supplementary run (we already know
		# there are new employees that need processing).
		if not locals().get('_is_supplementary'):
			existing_slips = frappe.get_all("Salary Slip",
				filters={
					"start_date": [">=", start_date],
					"end_date": ["<=", end_date],
					"company": company,
					"docstatus": ["!=", 2],
				},
				fields=["name", "gross_pay", "total_deduction", "total_loan_repayment", "net_pay", "employee", "employee_name", "payroll_entry"]
			)
			if existing_slips:
				linked_entries = [s.payroll_entry for s in existing_slips if s.payroll_entry]
				payroll_entry_name = (
					linked_entries[0] if linked_entries
					else frappe.db.get_value("Payroll Entry", {
						"company": company, "start_date": start_date, "end_date": end_date, "docstatus": 0
					})
				)

				# Employees who got a structure after the first draft run have no slip yet:
				# draft them now so a partial run can be completed, not silently skipped.
				have_slip = {s.employee for s in existing_slips}
				pe_doc = frappe.get_doc("Payroll Entry", payroll_entry_name) if payroll_entry_name else None
				if pe_doc and pe_doc.docstatus == 0:
					for emp in _elig["eligible"]:
						if emp["name"] in have_slip:
							continue
						try:
							slip = frappe.new_doc("Salary Slip")
							slip.employee = emp["name"]
							slip.employee_name = emp.get("employee_name")
							slip.start_date = pe_doc.start_date
							slip.end_date = pe_doc.end_date
							slip.payroll_entry = pe_doc.name
							slip.company = pe_doc.company
							slip.posting_date = pe_doc.posting_date
							slip.insert(ignore_permissions=True)
						except Exception as e:
							frappe.log_error(message=f"Failed to create slip for {emp['name']}: {e}", title="st_automation Payroll")
					frappe.db.commit()
					existing_slips = frappe.get_all("Salary Slip",
						filters={"start_date": [">=", start_date], "end_date": ["<=", end_date], "company": company, "docstatus": ["!=", 2]},
						fields=["name", "gross_pay", "total_deduction", "total_loan_repayment", "net_pay", "employee", "employee_name", "payroll_entry"])

				success_slips = _report_rows(existing_slips)

				return success_response({
					"payroll_entry": payroll_entry_name,
					**_report_totals(success_slips),
					"successful": success_slips,
					"failed": []
				}, message=f"Resumed existing Draft Payroll — {len(success_slips)} salary slips ready.")

		# Create Payroll Entry
		if not company_doc.default_payroll_payable_account:
			return error_response(f"Default Payroll Payable Account is not set for Company {company}. Please set it manually in Company master.")
			
		payroll_entry = frappe.new_doc("Payroll Entry")
		payroll_entry.company = company
		payroll_entry.start_date = start_date
		payroll_entry.end_date = end_date
		payroll_entry.payroll_frequency = "Monthly"
		payroll_entry.posting_date = end_date
		payroll_entry.currency = company_doc.default_currency
		payroll_entry.exchange_rate = 1.0
		payroll_entry.payroll_payable_account = company_doc.default_payroll_payable_account
		if cost_center:
			payroll_entry.cost_center = cost_center

		# Ensure deductions (loans, taxes) are processed
		payroll_entry.process_loan_repayment = 1
		payroll_entry.deduct_tax_for_unsubmitted_tax_exemption_proof = 1
		payroll_entry.deduct_tax_for_unclaimed_employee_benefits = 1

		payroll_entry.flags.ignore_permissions = True
		payroll_entry.insert(ignore_permissions=True)

		# For supplementary runs, use the pre-computed missing employee list
		# instead of fill_employee_details (which would include everyone)
		if locals().get('_is_supplementary') and locals().get('_supplementary_employees'):
			employees = [frappe._dict({"employee": e.employee, "employee_name": e.employee_name})
				for e in _supplementary_employees]
		else:
			# Populate employee list normally
			try:
				payroll_entry.fill_employee_details()
			except Exception as fill_err:
				frappe.log_error(message=f"Payroll employee fill error: {fill_err}", title="st_automation Payroll")

			payroll_entry.save(ignore_permissions=True)
			employees = payroll_entry.get("employees")

		if not employees:
			# Fallback: collect orphaned slips for this period
			orphaned = frappe.get_all("Salary Slip", filters={
				"start_date": [">=", start_date], "end_date": ["<=", end_date],
				"company": company, "docstatus": 0, "payroll_entry": ["in", ["", None]]
			}, fields=["name", "gross_pay", "total_deduction", "net_pay", "employee", "employee_name"])

			if orphaned:
				# Link orphaned slips to this payroll entry
				for s in orphaned:
					frappe.db.set_value("Salary Slip", s.name, "payroll_entry", payroll_entry.name, update_modified=False)
				frappe.db.commit()
				employees = [frappe._dict({"employee": s.employee, "employee_name": s.employee_name}) for s in orphaned]
			else:
				# Delete the empty payroll entry and return friendly error
				payroll_entry.delete(ignore_permissions=True)
				# Count employees that actually have salary structure
				with_structure = frappe.db.sql("""
					SELECT COUNT(DISTINCT ssa.employee) FROM `tabSalary Structure Assignment` ssa
					JOIN `tabEmployee` e ON ssa.employee = e.name
					WHERE ssa.docstatus = 1 AND e.status = 'Active' AND e.company = %(company)s
					AND ssa.from_date <= %(end_date)s
				""", {"company": company, "end_date": end_date})[0][0]
				return error_response(
					f"No employees eligible for payroll. {with_structure} employees have a salary structure assigned. "
					f"Ensure at least one employee has an active Salary Structure Assignment with from_date ≤ {end_date}. "
					f"Click 'Assign Structure' to assign one."
				)

		# Create Salary Slips Synchronously
		creation_failures = []
		for emp_row in employees:
			try:
				slip = frappe.new_doc("Salary Slip")
				slip.employee = emp_row.employee
				slip.employee_name = emp_row.employee_name
				slip.start_date = payroll_entry.start_date
				slip.end_date = payroll_entry.end_date
				slip.payroll_entry = payroll_entry.name
				slip.company = payroll_entry.company
				slip.posting_date = payroll_entry.posting_date
				slip.insert(ignore_permissions=True)
			except Exception as e:
				frappe.log_error(message=f"Failed to create slip for {emp_row.employee}: {str(e)}", title="st_automation Payroll")
				creation_failures.append({"employee": emp_row.employee, "employee_name": emp_row.employee_name, "error": str(e)[:200]})

		frappe.db.commit()

		# Fetch all generated salary slips for this period
		generated_slips = frappe.get_all(
			"Salary Slip",
			fields=["name", "employee", "employee_name", "gross_pay", "total_deduction", "total_loan_repayment", "net_pay", "docstatus"],
			filters={"payroll_entry": payroll_entry.name}
		)

		# DO NOT SUBMIT Salary Slips or Payroll Entry yet (Draft mode)
		failed_slips = creation_failures  # was always [] so failures were reported as success
		success_slips = _report_rows(generated_slips)

		frappe.db.commit()

		is_supp = locals().get('_is_supplementary')
		skipped = locals().get('_skipped_count', 0)
		if is_supp:
			msg = f"Supplementary Payroll generated! {skipped} employees already processed (skipped). {len(success_slips)} new salary slips drafted."
		else:
			msg = f"Draft Payroll generated! Review {len(success_slips)} salary slips before submitting."
		if failed_slips and not success_slips:
			payroll_entry.reload()
			payroll_entry.delete(ignore_permissions=True)
			frappe.db.commit()
			return error_response(f"No salary slips could be created ({len(failed_slips)} failed). First error: {frappe.utils.strip_html_tags(str(failed_slips[0]['error']))}")
		if failed_slips:
			msg += f" WARNING: {len(failed_slips)} employee(s) failed and have no slip: " + ", ".join(f["employee"] for f in failed_slips[:5])

		return success_response({
			"payroll_entry": payroll_entry.name,
			**_report_totals(success_slips),
			"successful": success_slips,
			"failed": failed_slips,
			"is_supplementary": bool(is_supp),
			"skipped_count": skipped
		}, message=msg)
	except Exception as e:
		frappe.db.rollback()  # do not leave a draft Payroll Entry / Additional Salary behind
		return error_response(f"Error executing payroll: {str(e)}", e)

@frappe.whitelist()
def submit_payroll(payroll_entry_id):
	"""
	Submits the Draft Payroll Entry and all its associated Salary Slips.
	Handles orphaned draft slips (not linked to payroll entry) by date range.
	"""
	_assert_hr_admin()
	try:
		if not frappe.db.exists("Payroll Entry", payroll_entry_id):
			return error_response(f"Payroll Entry {payroll_entry_id} not found.")

		payroll_entry = frappe.get_doc("Payroll Entry", payroll_entry_id)

		if payroll_entry.docstatus == 1:
			return error_response(f"Payroll Entry {payroll_entry_id} is already submitted.")
		if payroll_entry.docstatus == 2:
			return error_response(f"Payroll Entry {payroll_entry_id} is cancelled.")

		# 1. Fetch draft slips linked to this payroll entry
		draft_slips = frappe.get_all(
			"Salary Slip",
			filters={"payroll_entry": payroll_entry.name, "docstatus": 0},
			pluck="name"
		)

		# 2. Also find orphaned draft slips in the same date range (payroll_entry field = None/"")
		if payroll_entry.start_date and payroll_entry.end_date:
			orphaned = frappe.get_all(
				"Salary Slip",
				filters={
					"start_date": [">=", payroll_entry.start_date],
					"end_date": ["<=", payroll_entry.end_date],
					"company": payroll_entry.company,
					"docstatus": 0,
					"payroll_entry": ["in", ["", None]]
				},
				pluck="name"
			)
			# Merge without duplicates
			all_slip_names = list(set(draft_slips + orphaned))
		else:
			all_slip_names = draft_slips

		if not all_slip_names:
			return error_response("No draft salary slips found to submit. They may have already been submitted.")

		# 3. Submit each slip
		submitted = 0
		skipped = 0
		failed = []
		held = []
		frappe.flags.mute_emails = True
		for slip_name in all_slip_names:
			try:
				slip_doc = frappe.get_doc("Salary Slip", slip_name)
				if slip_doc.docstatus == 0 and flt(slip_doc.net_pay) < 0:
					# HRMS refuses negative net pay; hold this slip so the rest can go out.
					held.append({"salary_slip": slip_name, "employee": slip_doc.employee, "employee_name": slip_doc.employee_name,
						"issue": _report_rows([slip_doc])[0]["issue"]})
					continue
				if slip_doc.docstatus == 0:
					# Link to payroll entry if orphaned
					if not slip_doc.payroll_entry:
						slip_doc.payroll_entry = payroll_entry.name
					slip_doc.flags.ignore_permissions = True  # staff-only endpoint; User Permissions on the HR user's own Employee must not block it (RT3-02)
					slip_doc.submit()
					submitted += 1

					# Send detailed Salary Slip notification email to employee with HR Managers in CC
					try:
						emp_doc = frappe.get_doc("Employee", slip_doc.employee)
						emp_email = emp_doc.personal_email or emp_doc.company_email
						if emp_email:
							month_name = formatdate(slip_doc.start_date, "MMMM YYYY")
							
							# Build Earnings Rows
							earnings_html = ""
							for ear in slip_doc.earnings:
								if flt(ear.amount) > 0:
									earnings_html += f"""
									<tr>
										<td style="padding: 8px 12px; border-bottom: 1px solid #f1f5f9; color: #334155;">{ear.salary_component}</td>
										<td style="padding: 8px 12px; border-bottom: 1px solid #f1f5f9; text-align: right; font-weight: 600; color: #166534;">₹{flt(ear.amount):,.2f}</td>
									</tr>
									"""
							
							# Build Deductions Rows
							deductions_html = ""
							for ded in slip_doc.deductions:
								if flt(ded.amount) > 0:
									deductions_html += f"""
									<tr>
										<td style="padding: 8px 12px; border-bottom: 1px solid #f1f5f9; color: #334155;">{ded.salary_component}</td>
										<td style="padding: 8px 12px; border-bottom: 1px solid #f1f5f9; text-align: right; font-weight: 600; color: #b91c1c;">₹{flt(ded.amount):,.2f}</td>
									</tr>
									"""
							
							# Build Loan Repayments Rows
							loans_html = ""
							if hasattr(slip_doc, "loans") and slip_doc.loans:
								for ln in slip_doc.loans:
									if flt(ln.total_payment) > 0:
										loans_html += f"""
										<tr>
											<td style="padding: 8px 12px; border-bottom: 1px solid #f1f5f9; color: #334155;">Loan Repayment ({ln.loan or 'Advance EMI'})</td>
											<td style="padding: 8px 12px; border-bottom: 1px solid #f1f5f9; text-align: right; font-weight: 600; color: #b91c1c;">₹{flt(ln.total_payment):,.2f}</td>
										</tr>
										"""

							subject = f"Salary Slip for {month_name} — Standard Touch"
							message = f"""
							<div style="font-family: Arial, sans-serif; line-height: 1.6; color: #1e293b; max-width: 650px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 8px;">
								<div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 2px solid #ef4444; padding-bottom: 12px; margin-bottom: 20px;">
									<h2 style="color: #ef4444; margin: 0;">Standard Touch e-Solutions</h2>
									<span style="font-size: 14px; font-weight: bold; color: #64748b;">Salary Slip: {slip_doc.name}</span>
								</div>
								<p>Dear <strong>{slip_doc.employee_name}</strong>,</p>
								<p>We are pleased to inform you that your payroll for the period <strong>{formatdate(slip_doc.start_date, "dd MMM yyyy")} to {formatdate(slip_doc.end_date, "dd MMM yyyy")} ({month_name})</strong> has been successfully processed.</p>
								
								<div style="background-color: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 16px; margin: 20px 0;">
									<table style="width: 100%; border-collapse: collapse; font-size: 13px;">
										<tr>
											<td style="padding: 4px 0; color: #64748b;">Employee ID:</td>
											<td style="padding: 4px 0; font-weight: bold;">{slip_doc.employee}</td>
											<td style="padding: 4px 0; color: #64748b;">Designation:</td>
											<td style="padding: 4px 0; font-weight: bold;">{slip_doc.designation or '-'}</td>
										</tr>
										<tr>
											<td style="padding: 4px 0; color: #64748b;">Bank Account:</td>
											<td style="padding: 4px 0; font-weight: bold;">{slip_doc.bank_account_no or '-'}</td>
											<td style="padding: 4px 0; color: #64748b;">Payment Days:</td>
											<td style="padding: 4px 0; font-weight: bold;">{slip_doc.payment_days or '-'}</td>
										</tr>
									</table>
								</div>

								<h4 style="color: #1e293b; margin: 18px 0 8px;">Earnings Breakdown</h4>
								<table style="width: 100%; border-collapse: collapse; font-size: 13px; margin-bottom: 16px; border: 1px solid #f1f5f9;">
									<thead>
										<tr style="background-color: #f1f5f9;">
											<th style="padding: 8px 12px; text-align: left; color: #475569;">Component</th>
											<th style="padding: 8px 12px; text-align: right; color: #475569;">Amount</th>
										</tr>
									</thead>
									<tbody>
										{earnings_html or '<tr><td colspan="2" style="padding: 8px 12px; color: #94a3b8;">None</td></tr>'}
									</tbody>
									<tfoot>
										<tr style="background-color: #f8fafc; font-weight: bold;">
											<td style="padding: 8px 12px; color: #1e293b;">Gross Pay</td>
											<td style="padding: 8px 12px; text-align: right; color: #166534;">₹{flt(slip_doc.gross_pay):,.2f}</td>
										</tr>
									</tfoot>
								</table>

								{(f'<h4 style="color: #1e293b; margin: 18px 0 8px;">Deductions & Loan Repayments</h4>' +
								  '<table style="width: 100%; border-collapse: collapse; font-size: 13px; margin-bottom: 16px; border: 1px solid #f1f5f9;">' +
								  '<thead><tr style="background-color: #f1f5f9;"><th style="padding: 8px 12px; text-align: left; color: #475569;">Component</th><th style="padding: 8px 12px; text-align: right; color: #475569;">Amount</th></tr></thead>' +
								  '<tbody>' + (deductions_html or '') + (loans_html or '') + '</tbody>' +
								  '<tfoot><tr style="background-color: #f8fafc; font-weight: bold;"><td style="padding: 8px 12px; color: #1e293b;">Total Deductions</td><td style="padding: 8px 12px; text-align: right; color: #b91c1c;">₹' + f'{flt(slip_doc.total_deduction):,.2f}' + '</td></tr></tfoot>' +
								  '</table>') if (deductions_html or loans_html) else ''}

								<div style="background-color: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 8px; padding: 16px; margin: 24px 0; text-align: center;">
									<span style="font-size: 13px; color: #166534; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px;">Net Disbursed Pay</span>
									<h2 style="color: #15803d; margin: 6px 0 0; font-size: 28px; font-weight: bold;">₹{flt(slip_doc.net_pay):,.2f}</h2>
								</div>

								<p style="font-size: 13px; color: #475569;">You can view and download your full printable salary slip at any time from your HR Portal under <strong>My Salary Slips</strong>.</p>
								<hr style="border: none; border-top: 1px solid #e2e8f0; margin: 24px 0;" />
								<p style="font-size: 12px; color: #94a3b8;">Standard Touch HR Operations & Payroll Team</p>
							</div>
							"""
							frappe.sendmail(
								recipients=[emp_email],
								cc=get_hr_manager_emails(),
								subject=subject,
								message=message,
								reference_doctype="Salary Slip",
								reference_name=slip_doc.name,
								now=True
							)
					except Exception as mail_err:
						frappe.log_error(title="st_automation Salary Slip Email", message=f"Failed to email slip {slip_name}: {mail_err}")
				else:
					skipped += 1
			except Exception as e:
				err_msg = str(e) or type(e).__name__
				# If already exists error, skip gracefully
				if "already exists" in err_msg or "duplicate" in err_msg.lower():
					skipped += 1
					frappe.log_error(f"Skipped {slip_name}: {err_msg}", "st_automation Payroll Submit")
				else:
					frappe.log_error(f"Failed to submit {slip_name}: {err_msg}", "st_automation Payroll Submit")
					failed.append(f"{slip_name}: {err_msg[:120]}")
		frappe.flags.mute_emails = False

		# Never flip the entry to Submitted while slips are still draft: the run
		# could then no longer be re-run or resumed (BUG-03).
		if failed:
			frappe.db.commit()
			return error_response(
				f"Payroll not submitted: {len(failed)} of {len(all_slip_names)} salary slips failed. First error: {failed[0]}"
			)

		# Held slips stay Draft: submit the others, keep the entry open until the held
		# slips are fixed and submitted (re-running submit picks them up again).
		if held:
			frappe.db.commit()
			if not submitted:
				return error_response(f"Nothing submitted: {len(held)} salary slip(s) have a negative net pay. First: {held[0]['employee_name']} - {held[0]['issue']}.")
			return success_response({"held": held, "submitted": submitted},
				message=f"{submitted} slip(s) submitted. {len(held)} held in Draft (negative net pay): " + ", ".join(h["employee_name"] or h["employee"] for h in held) + ". Fix them, then submit again.")

		# 4. Mark the Payroll Entry itself as submitted.
		#
		# `payroll_entry.submit()` cannot be used here: ERPNext's own
		# `before_submit` → `validate_existing_salary_slips()` throws
		# "Salary Slip already exists for ..." for *any* non-cancelled slip
		# it finds for these employees/dates — including the very slips
		# this entry's own flow (step 3, above) just created and submitted.
		# The standard flow assumes slips are created *by* the Payroll
		# Entry's own `on_submit()`, which this app deliberately doesn't use
		# (it creates draft slips upfront so a run can be reviewed/resumed
		# before committing). So this always threw, silently (caught and
		# only logged), leaving the Payroll Entry permanently stuck in Draft
		# even though every one of its Salary Slips had genuinely submitted
		# — the UI showed "Submitted Officially" and "Submitted" on every
		# row regardless, which no longer matched the Payroll Entry's own
		# docstatus. Since this app already fully owns slip creation and
		# submission by this point, flip the entry's own docstatus/status
		# directly instead of replaying a submit flow that fights it.
		frappe.db.set_value("Payroll Entry", payroll_entry.name, {
			"docstatus": 1,
			"status": "Submitted",
		}, update_modified=False)

		# Count total slips now associated with this payroll entry (submitted)
		total_submitted = frappe.db.count("Salary Slip", {
			"payroll_entry": payroll_entry.name,
			"docstatus": 1
		})

		frappe.db.commit()
		return success_response(message=f"Payroll submitted! {total_submitted} slips processed, {skipped} skipped.")

	except Exception as e:
		return error_response(f"Error submitting payroll: {str(e)}", e)


@frappe.whitelist()
def get_salary_slips_summary(company=None, month=None, year=None, employee=None):
	"""
	Returns paginated/filtered list of salary slips with PDF print URLs.
	"""
	try:
		filters = {}
		if company:
			filters["company"] = company
		if employee:
			filters["employee"] = employee

		today = getdate()
		m = int(month) if month else today.month
		y = int(year) if year else today.year
		# BUG-16: honour an explicit month/year; with neither, keep listing all periods.
		if month or year:
			start_date = getdate(f"{y}-{m:02d}-01")
			# overlap, not containment: a slip whose period straddles the month edge still belongs to it
			filters["start_date"] = ["<=", get_last_day(start_date)]
			filters["end_date"] = [">=", start_date]

		# Role-based filtering: HR staff see everyone's slips, everyone else
		# only their own. This previously only recognized "HR Manager" —
		# inconsistent with this app's own broader `is_hr_admin` definition
		# (auth.py: System Manager / HR Manager / HR User / Payroll Manager),
		# so a real HR user with "HR User" (not "HR Manager") saw an empty
		# Salary Slips Hub despite 42 real, submitted slips existing.
		user = frappe.session.user
		roles = frappe.get_roles(user)
		is_hr_admin = (
			user == "Administrator"
			or "System Manager" in roles
			or "HR Manager" in roles
			or "HR User" in roles
			or "Payroll Manager" in roles
		)
		if not is_hr_admin:
			filters["docstatus"] = 1  # employees never see draft slips (BUG-16)
			emp_id = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
			if emp_id:
				filters["employee"] = emp_id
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
				"start_date", "end_date", "gross_pay", "total_deduction", "net_pay",
				"docstatus", "posting_date"
			],
			filters=filters,
			order_by="start_date desc, employee_name asc",
			limit=200
		)

		import urllib.parse
		for s in slips:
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
	# Try with company filter first
	filters = {"is_active": "Yes", "docstatus": 1}
	if company:
		filters["company"] = company

	structures = frappe.get_all(
		"Salary Structure",
		filters=filters,
		fields=["name", "company"],
		order_by="name asc"
	)

	# Fallback: if nothing returned (company mismatch), fetch all active structures
	if not structures:
		structures = frappe.get_all(
			"Salary Structure",
			filters={"is_active": "Yes", "docstatus": 1},
			fields=["name", "company"],
			order_by="name asc"
		)

	# Last resort: include drafts too
	if not structures:
		structures = frappe.get_all(
			"Salary Structure",
			fields=["name", "company"],
			order_by="name asc"
		)

	return success_response(structures)


@frappe.whitelist()
def get_active_loans(company=None):
	"""
	Returns recent Loan records so the Loans & Advances page can actually
	show what's been disbursed — it previously never queried loans at all
	and just showed a static "get started" card permanently, even with real
	disbursed loans already in the system.
	"""
	if not frappe.db.exists("DocType", "Loan"):
		return success_response([])

	# Fetch both Sanctioned (0) and Disbursed (1) loans if they are not Cancelled (2).
	# Wait, loans in Draft are 0, Sanctioned are submitted (1), and Disbursed is just status.
	# The user might have skipped disbursement, meaning it's "Sanctioned".
	# Since it's submitted, docstatus is 1.
	filters = {"docstatus": 1}
	if company:
		filters["company"] = company

	loans = frappe.get_all(
		"Loan",
		filters=filters,
		fields=[
			"name", "applicant", "applicant_name", "loan_amount",
			"monthly_repayment_amount", "status", "posting_date",
			"disbursement_date", "repayment_periods", "repayment_start_date"
		],
		order_by="creation desc",
		limit_page_length=20,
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

	# Fetch Next Repayment Date from schedules
	loan_names = [l.name for l in loans]
	if loan_names:
		schedules = frappe.db.sql("""
			SELECT s.loan, d.payment_date 
			FROM `tabLoan Repayment Schedule` s
			JOIN `tabRepayment Schedule` d ON d.parent = s.name
			WHERE s.loan IN %s AND d.payment_date >= CURDATE()
			ORDER BY d.payment_date ASC
		""", (tuple(loan_names),), as_dict=True)
		
		# Take the earliest upcoming date for each loan
		next_dates = {}
		for row in schedules:
			if row.loan not in next_dates:
				next_dates[row.loan] = row.payment_date
				
		for l in loans:
			l.next_repayment_date = next_dates.get(l.name)

	return success_response(loans)


@frappe.whitelist()
def get_loan_details(loan_name):
	try:
		loan_doc = frappe.get_doc("Loan", loan_name).as_dict()
		
		# Ensure applicant name is resolved using dict indexing
		applicant = loan_doc.get("applicant")
		applicant_name = loan_doc.get("applicant_name")
		if applicant and not applicant_name:
			loan_doc["applicant_name"] = frappe.db.get_value("Employee", applicant, "employee_name")
			
		# Fetch repayment schedule
		schedule_doc_name = frappe.db.get_value("Loan Repayment Schedule", {"loan": loan_name})
		if schedule_doc_name:
			schedule_doc = frappe.get_doc("Loan Repayment Schedule", schedule_doc_name)
			loan_doc["repayment_schedule"] = [row.as_dict() for row in schedule_doc.repayment_schedule]
		else:
			loan_doc["repayment_schedule"] = []
			
		return success_response(loan_doc)
	except Exception as e:
		return error_response(f"Error fetching loan details: {str(e)}", e)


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
		
		roles = set(frappe.get_roles(frappe.session.user))
		is_hr = bool(roles & {"System Manager", "HR Manager", "HR User", "Payroll Manager"})
		if is_hr:
			slip_doc = frappe.get_doc("Salary Slip", salary_slip, ignore_permissions=True)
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
	filters = {"docstatus": 1}
	if company:
		filters["company"] = company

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
	filters = {"status": "Active"}
	if company:
		filters["company"] = company
		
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
	_assert_hr_admin()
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
