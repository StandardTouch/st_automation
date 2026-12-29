"""The review of one payroll period: one row for each employee, counts, payable totals, pending list.

Built from the documents only (`reconcile`, `eligibility`). The screen shows these figures as they are.
"""
from frappe.utils import flt, get_datetime

from st_automation.payroll import access

PAID = ("payroll_completed", "payment_completed")
_AMOUNTS = ("gross_pay", "regular_deduction", "loan_repayment", "net_pay")


def build(state, people):
	"""`category` is one of ready, held, submitted, other (a draft that was not prepared here),
	excluded, failed, not_prepared and missing_structure."""
	known = {e["name"]: e for e in [*people["eligible"], *people["excluded"], *people["not_applicable"]]}
	cancelled = {r["salary_slip"]: r for r in state["cancelled"]}
	rows, with_slip = [], set()
	for r in state["rows"]:
		with_slip.add(r["employee"])
		category = "submitted" if r["status"] == "Submitted" else "other" if not r["managed"] else "held" if r["held"] else "ready"
		rows.append(_row(known.get(r["employee"]), r, category, state))
	for e in people["eligible"]:
		if e["name"] in with_slip:
			continue
		if e["state"] == "Excluded":
			# The discarded draft shows what was left out. It is not part of any total.
			rows.append(_row(e, cancelled.get(people["exclusions"][e["name"]].salary_slip), "excluded", state))
		else:
			rows.append(_row(e, None, "failed" if e["name"] in state["failed"] else "not_prepared", state))
	for e in people["excluded"]:
		if e["name"] not in with_slip:
			rows.append(_row(e, None, "excluded" if e["exclusion"] else "missing_structure", state))
	rows.sort(key=lambda r: ((r["employee_name"] or "").lower(), r["employee"]))

	counts = {c: sum(r["category"] == c for r in rows) for c in (
		"ready", "held", "submitted", "other", "excluded", "failed", "not_prepared", "missing_structure")}
	counts.update(
		considered=len(known), eligible=len(people["eligible"]), selected=len(people["pending"]), not_payable=len(people["not_applicable"]),
		drafts=counts["ready"] + counts["held"] + counts["other"],
		reviewed=len(rows) - counts["not_prepared"] - counts["missing_structure"],
		attention=counts["held"] + counts["failed"] + counts["missing_structure"] + counts["other"],
	)
	ready = [r for r in rows if r["category"] == "ready"]
	return {
		"rows": rows,
		"counts": counts,
		"payable": {f: round(sum(r[f] for r in ready), state["precision"]) for f in _AMOUNTS},
		"pending": _pending(rows, state, known),
	}


def _row(employee, slip, category, state):
	employee, slip = employee or {}, slip or {}
	failure = state["failed"].get(employee.get("name")) if category == "failed" else None
	exclusion = employee.get("exclusion")
	if category == "excluded":
		issue = exclusion["reason"]
	elif failure:
		issue = failure["error"]
	else:
		issue = slip.get("issue") or (employee.get("reason") if category == "missing_structure" else None)
	if category == "other":
		issue = "; ".join(filter(None, [slip.get("issue"), "Draft was not prepared in HR Operations. Change it in Desk."]))
	return {
		"employee": slip.get("employee") or employee.get("name"),
		"employee_name": slip.get("employee_name") or employee.get("employee_name"),
		"department": employee.get("department"), "designation": employee.get("designation"),
		"salary_structure": employee.get("salary_structure"), "assigned_on": employee.get("assigned_on"),
		"category": category, "issue": issue, "exclusion": exclusion,
		"salary_slip": slip.get("salary_slip"), "payroll_entry": slip.get("payroll_entry") or (failure or {}).get("payroll_entry"),
		**{f: slip.get(f) for f in _AMOUNTS},
	}


def _pending(rows, state, known):
	"""Who still has to be paid for this period, beside the drafts that are under review."""
	main = next((r for r in state["runs"] if r["name"] == state["main_entry"]), None)
	paid_runs = {r["name"] for r in state["runs"] if r["status"] in PAID}
	pending = []
	for r in rows:
		exclusion = r["exclusion"]
		if r["category"] == "excluded":
			reason, status = exclusion["reason"], "Excluded"
		elif exclusion and exclusion["status"] == "Supplementary Drafted" and r["payroll_entry"] not in paid_runs:
			reason, status = exclusion["reason"], "Supplementary draft prepared"
		elif r["category"] == "failed":
			reason, status = f"Calculation failed: {r['issue']}", "Not prepared"
		elif not main:
			continue
		elif r["category"] == "not_prepared":
			later = r["assigned_on"] and get_datetime(r["assigned_on"]) > get_datetime(main["created_on"])
			reason, status = "Salary structure was assigned after the payroll was prepared" if later else "Not part of the payroll that was prepared", "Not prepared"
		elif r["category"] == "missing_structure":
			reason, status = "Missing salary structure", "Not payable yet"
		else:
			continue
		eligible = known.get(r["employee"], {})
		pending.append({
			**{k: r[k] for k in ("employee", "employee_name", "department", "designation", "category", "exclusion", "salary_slip")},
			"original_entry": state["main_entry"], "reason": reason, "resolution": status,
			"excluded_on": str(exclusion["excluded_on"]) if exclusion else None,
			"eligibility": eligible.get("reason") or "Eligible",
			"can_select": bool(state["main_completed"] and "state" in eligible and r["category"] in ("excluded", "failed", "not_prepared")),
		})
	return pending


def breakdown(slip):
	"""The lines behind the amounts of one slip (a document or a calculated dict)."""
	with_loans = access.can("view_loans")
	lines = lambda table: [{"label": d.get("salary_component"), "amount": flt(d.get("amount"))} for d in slip.get(table) or [] if not d.get("do_not_include_in_total")]  # noqa: E731
	loan = flt(slip.get("total_loan_repayment"))
	return {
		"salary_slip": slip.get("name"), "employee": slip.get("employee"), "employee_name": slip.get("employee_name"),
		"payment_days": flt(slip.get("payment_days")), "total_working_days": flt(slip.get("total_working_days")),
		"absent_days": flt(slip.get("absent_days")), "leave_without_pay": flt(slip.get("leave_without_pay")),
		"earnings": lines("earnings"), "deductions": lines("deductions"),
		"loans": [{
			"loan": d.get("loan") if with_loans else None,
			"principal": flt(d.get("principal_amount")), "interest": flt(d.get("interest_amount")), "total": flt(d.get("total_payment")),
		} for d in slip.get("loans") or [] if flt(d.get("total_payment"))],
		"gross_pay": flt(slip.get("gross_pay")), "regular_deduction": flt(slip.get("total_deduction")),
		"loan_repayment": loan, "net_pay": flt(slip.get("net_pay")),
	}
