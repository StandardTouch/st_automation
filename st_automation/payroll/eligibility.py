"""The single rule for who is payable in a payroll period.

Preview, generation, resume, supplementary runs and submission all use `evaluate`.
"""
import hashlib
import json

import frappe
from frappe.utils import getdate

from st_automation.payroll import exclusions


def as_list(value):
	"""Frappe passes list arguments as JSON strings; accept both."""
	if not value:
		return []
	if isinstance(value, str):
		try:
			value = json.loads(value)
		except ValueError:
			return []
	return [str(v) for v in value] if isinstance(value, (list, tuple, set)) else []


def classify(employees, assignments, structures, start_date, end_date, currency=None, payable_account=None):
	"""Classify employees for a payroll period. Pure (no DB), unit-tested.

	employees:   dicts with name, employee_name, status, date_of_joining, relieving_date
	assignments: SUBMITTED salary structure assignments (employee, from_date, salary_structure, name,
	             payroll_payable_account)
	structures:  {structure name: {"docstatus", "is_active", "company", "currency", "payroll_frequency",
	             "salary_slip_based_on_timesheet"}}
	currency, payable_account: what the Payroll Entry will use. HRMS silently drops anyone who does
	             not match them; here they are listed as excluded, with the reason.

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
		# HRMS pays someone who left during the period; their last slip ends on the relieving date.
		left_in_period = e.get("status") == "Left" and e.get("relieving_date") and getdate(e["relieving_date"]) >= start
		if e.get("status") and e["status"] != "Active" and not left_in_period:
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
		problem = _structure_problem(latest, (structures or {}).get(latest["salary_structure"]), e.get("company"), currency, payable_account)
		if problem:
			excluded.append({**base, "reason": problem})
			continue
		eligible.append({**base, "salary_structure": latest["salary_structure"], "assignment": latest.get("name")})
	return eligible, excluded, not_applicable


def _structure_problem(assignment, structure, company, currency, payable_account):
	"""Why HRMS would not pay this employee with this structure, else None. Unknown values are not checked."""
	name, st = assignment["salary_structure"], structure or {}
	if st.get("docstatus") != 1 or st.get("is_active") != "Yes":
		return f"Salary structure {name} is not active and submitted"
	if company and st.get("company") and st["company"] != company:
		return f"Salary structure {name} belongs to {st['company']}"
	if st.get("salary_slip_based_on_timesheet"):
		return f"Salary structure {name} is based on timesheets, not on a monthly salary"
	if st.get("payroll_frequency") and st["payroll_frequency"] != "Monthly":
		return f"Salary structure {name} is paid {st['payroll_frequency']}, not Monthly"
	if currency and st.get("currency") and st["currency"] != currency:
		return f"Salary structure {name} is in {st['currency']}, payroll runs in {currency}"
	account = assignment.get("payroll_payable_account")
	if payable_account and account and account != payable_account:
		return f"Salary structure assignment uses payable account {account}, payroll uses {payable_account}"
	return None


def period_token(start_date, end_date):
	return f"{getdate(start_date)}:{getdate(end_date)}"


def snapshot_of(company, start_date, end_date, eligible, excluded, slips=(), exclusions=()):
	"""Fingerprint of the exact period, who is included/excluded (and with which structure),
	the salary slips that already exist, and who was left out by hand.

	A user's acknowledgement is only valid for the snapshot they were shown. If an employee is
	added, removed, moves between lists, or their effective structure changes, the snapshot
	changes and the old acknowledgement is rejected. The same happens when a slip is created,
	submitted or cancelled in between, which also makes a repeated click harmless.
	"""
	payload = {
		"company": company,
		"period": period_token(start_date, end_date),
		"eligible": sorted((e["name"], e.get("assignment") or "", e.get("salary_structure") or "") for e in eligible),
		"excluded": sorted(e["name"] for e in excluded),
		"slips": sorted((s["salary_slip"], s["status"]) for s in slips),
		"exclusions": sorted((x["name"], x["status"]) for x in exclusions),
	}
	return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:32]


def confirmation_error(result, current_snapshot, supplied_snapshot, acknowledged_excluded):
	"""Return an error message if the run may not proceed, else None.

	Rules, enforced server-side regardless of the UI:
	  1. at least one eligible employee;
	  2. the caller supplied the snapshot of the CURRENT eligibility (period + lists);
	  3. every currently excluded employee was acknowledged.
	"""
	if not result["eligible"]:
		return "No employees are eligible for payroll: none of them has an active, submitted salary structure."
	if not supplied_snapshot or supplied_snapshot != current_snapshot:
		return (
			"Payroll eligibility or salary slips changed, or were not confirmed for this period. "
			"Review the current employees and salary slips and confirm again."
		)
	if result["excluded"]:
		acknowledged = set(as_list(acknowledged_excluded))
		missing = [e["name"] for e in result["excluded"] if e["name"] not in acknowledged]
		if missing:
			return (
				f"{len(missing)} employee(s) without a usable salary structure will be skipped and must be "
				"acknowledged before running payroll."
			)
	return None


def evaluate(company, start_date, end_date, slips=()):
	"""Read-only. `slips` are the live rows of `reconcile.period_state` for the same period.

	Each eligible employee carries `state`: Ready, Excluded (by hand), or the status of the slip they
	already have. `excluded` are employees without a usable salary structure.
	"""
	currency, payable_account = frappe.db.get_value(
		"Company", company, ["default_currency", "default_payroll_payable_account"]
	) or (None, None)
	# Past leavers are left out, otherwise the "not payable" list would grow for ever.
	employees = frappe.db.sql(
		"""select name, employee_name, status, date_of_joining, relieving_date, company, department, designation
		from `tabEmployee`
		where company = %s and not (status = 'Left' and ifnull(relieving_date, %s) < %s)
		order by employee_name, name""",
		(company, "1900-01-01", getdate(start_date)),
		as_dict=True,
	)
	names = [e.name for e in employees]
	assignments = frappe.get_all(
		"Salary Structure Assignment",
		filters={"docstatus": 1, "company": company, "from_date": ["<=", end_date], "employee": ["in", names]},
		fields=["name", "employee", "from_date", "salary_structure", "payroll_payable_account", "creation"],
	) if names else []
	used = list({a.salary_structure for a in assignments})
	structures = {s.name: s for s in frappe.get_all(
		"Salary Structure",
		filters={"name": ["in", used]},
		fields=["name", "docstatus", "is_active", "company", "currency", "payroll_frequency", "salary_slip_based_on_timesheet"],
	)} if used else {}

	eligible, excluded, not_applicable = classify(
		employees, assignments, structures, start_date, end_date, currency, payable_account
	)
	by_employee = {s["employee"]: s for s in slips}
	left_out = exclusions.open_in(company, start_date, end_date)
	details = {e.name: e for e in employees}
	assigned_on = {a.name: a.creation for a in assignments}
	for e in [*eligible, *excluded, *not_applicable]:
		e.update(department=details[e["name"]].department, designation=details[e["name"]].designation)
		e["exclusion"] = exclusions.visible(left_out.get(e["name"]))
	for e in eligible:
		slip = by_employee.get(e["name"])
		e["state"] = slip["status"] if slip else "Excluded" if e["name"] in left_out else "Ready"
		e["salary_slip"] = slip["salary_slip"] if slip else None
		e["assigned_on"] = assigned_on.get(e["assignment"])
	return {
		"eligible": eligible,
		"excluded": excluded,
		"not_applicable": not_applicable,
		"pending": [e["name"] for e in eligible if e["state"] == "Ready"],
		"exclusions": left_out,
		"snapshot": snapshot_of(company, start_date, end_date, eligible, excluded, slips, left_out.values()),
	}
