"""What the payroll documents of a period really say. Read-only.

Statuses always come from the documents: a slip is Submitted only when its docstatus
says so, and a run is completed only when its accounting exists. The Payroll Entry's own
docstatus is never taken as proof of anything.
"""
import hashlib
import json

import frappe
from frappe.utils import flt, getdate

from st_automation.payroll.lock import is_locked
from st_automation.payroll.period import has_started

LABELS = {
	"ready": "Ready to process",
	"drafts_generated": "Draft payroll",
	"processing": "Processing",
	"payroll_completed": "Submitted and accounted, payment pending",
	"payment_completed": "Paid",
	"failed": "Failed",
	"requires_attention": "Requires attention",
	"empty": "No salary slips",
	"nothing_to_process": "Nothing to process",
}
# The period shows the status of its least advanced run.
_ORDER = ("requires_attention", "failed", "drafts_generated", "payroll_completed", "payment_completed")


def period_state(company, start_date, end_date):
	"""Runs, salary slips, totals and derived status of every payroll document in the period."""
	period = {"company": company, "start": getdate(start_date), "end": getdate(end_date)}
	currency = frappe.db.get_value("Company", company, "default_currency")
	precision = frappe.get_precision("Salary Slip", "net_pay", currency=currency)
	rows = _slip_rows(period, precision)
	live = [r for r in rows if r["status"] != "Cancelled"]
	runs = _runs(period, live, precision)
	unlinked = [r for r in live if not r["payroll_entry"]]

	statuses = {r["status"] for r in runs} - {"empty"}
	if unlinked or any(r["payroll_entry"] and r["payroll_entry"] not in {x["name"] for x in runs} for r in live):
		statuses.add("requires_attention")
	attempts = _attempts(company, period)
	for r in runs:
		r["status_label"] = _label(r, attempts.get(r["name"]), has_started(period["start"]))
	if is_locked(company):
		status = "processing"
		label = "Submission in progress" if "Processing" in attempts.values() else LABELS[status]
	else:
		status = next((s for s in _ORDER if s in statuses), "ready")
		label = next((r["status_label"] for r in runs if r["status"] == status), LABELS[status])
	# A run prepared for everybody. Later runs beside it are supplementary.
	mains = [r for r in runs if r["run_type"] != "Supplementary" and r["total_processed"]]
	have_slip = {r["employee"] for r in live}
	open_mains = [r for r in mains if r["status"] not in ("payroll_completed", "payment_completed")]
	return {
		"main_entry": mains[0]["name"] if mains else None,
		"main_completed": bool(mains) and not open_mains,
		# Not prepared here, so it cannot be submitted here, and a supplementary payroll has to wait for it.
		"main_blocked": next((r["name"] for r in open_mains if not r["managed"]), None),
		"old_payroll": _old_payroll(rows, runs, period),
		"failed": {f["employee"]: f for r in runs for f in r.pop("failed") if f["employee"] not in have_slip},
		"company": company,
		"start_date": str(period["start"]),
		"end_date": str(period["end"]),
		"status": status,
		"status_label": label,
		"runs": runs,
		"rows": live,
		"cancelled": [r for r in rows if r["status"] == "Cancelled"],
		"currency": currency,
		"precision": precision,
		**totals(live, precision),
		"calculation_snapshot": calculation_snapshot(live),
	}


def _old_payroll(rows, runs, period):
	"""What `corrections.discard_old_payroll` can clear: runs and loose slips of this month that were made
	elsewhere and never reached accounting. A run with one booked slip is left to Finance as a whole."""
	inside = lambda r: getdate(r["start_date"]) >= period["start"] and getdate(r["end_date"]) <= period["end"]  # noqa: E731
	live = [r for r in rows if r["status"] != "Cancelled"]
	touched = {r["payroll_entry"] for r in live if r["booked"] or not inside(r)}
	old = [r["name"] for r in runs if not r["managed"] and r["total_processed"] and inside(r) and r["name"] not in touched]
	slips = [r for r in live if (r["payroll_entry"] in old if r["payroll_entry"] else inside(r) and not r["booked"])]
	return {"runs": old, "slips": [r["salary_slip"] for r in slips], "submitted": sum(r["status"] == "Submitted" for r in slips)} if slips else None


def calculation_snapshot(rows):
	"""Fingerprint of the amounts on the screen.

	The eligibility snapshot confirms who is paid. This one confirms how much: official submission
	must receive the value the reviewer saw, and `drafts.changed_amounts` tells whether the source
	records still give the same amounts.
	"""
	amounts = sorted([r["salary_slip"], r["status"], r["gross_pay"], r["total_deduction"], r["loan_repayment"], r["net_pay"]] for r in rows)
	return hashlib.sha256(json.dumps(amounts).encode()).hexdigest()[:32]


def report_row(s, precision=2):
	"""One salary slip for the screen, with the amounts stored on it.

	`total_deduction` includes loan repayments, which HRMS keeps in a separate field.
	"""
	status = {0: "Draft", 1: "Submitted", 2: "Cancelled"}[s.docstatus]
	loan, net = flt(s.total_loan_repayment), flt(s.net_pay)

	issues = []
	if status == "Draft" and net < 0:
		issues.append("Net pay is negative" + (f": loan repayment of {loan:,.{precision}f} exceeds earnings" if loan else ""))
	if status != "Cancelled" and not s.payroll_entry:
		issues.append("Not linked to a payroll entry")
	if status == "Submitted":
		if s.payroll_entry and s.get("entry_docstatus") != 1:
			issues.append("Payroll entry is not submitted")
		if flt(s.gross_pay) and not (s.get("accrual_docstatus") == 1 and s.get("accrual_posted")):
			issues.append("Salary accrual is missing from accounting")
		if s.get("loans_without_repayment"):
			issues.append("Loan deduction has no loan repayment")
	return {
		"salary_slip": s.name, "employee": s.employee, "employee_name": s.employee_name,
		"payroll_entry": s.payroll_entry or None, "status": status, "managed": bool(s.get("st_managed")),
		"gross_pay": flt(s.gross_pay), "loan_repayment": loan, "regular_deduction": flt(s.total_deduction),
		"total_deduction": round(flt(s.total_deduction) + loan, precision), "net_pay": net,
		"held": status == "Draft" and net < 0,
		"issue": "; ".join(issues) or None,
		"booked": bool(s.get("accrual_docstatus") == 1 or s.get("accrual_posted")),
		"start_date": str(s.get("start_date") or ""), "end_date": str(s.get("end_date") or ""),
	}


def totals(rows, precision=2):
	"""Totals over payable slips only; held slips are counted but never summed. The amounts are
	already rounded by HRMS, `round` only removes float noise from the sum."""
	payable = [r for r in rows if not r["held"]]
	return {
		"total_processed": len(rows),
		"draft_count": sum(r["status"] == "Draft" for r in rows),
		"submitted_count": sum(r["status"] == "Submitted" for r in rows),
		"held_count": len(rows) - len(payable),
		"total_gross": round(sum(r["gross_pay"] for r in payable), precision),
		"total_deductions": round(sum(r["total_deduction"] for r in payable), precision),
		"total_net_payout": round(sum(r["net_pay"] for r in payable), precision),
	}


def run_status(entry, rows, paid=0, precision=2):
	"""Status of one Payroll Entry from its live salary slips."""
	if not rows:
		return "failed" if entry.status == "Failed" else "empty"
	kinds = {r["status"] for r in rows}
	if kinds == {"Draft"}:
		return "drafts_generated"
	if len(kinds) > 1 or any(r["issue"] for r in rows):
		return "requires_attention"
	net = round(sum(r["net_pay"] for r in rows), precision)
	return "payment_completed" if net and round(flt(paid), precision) >= net else "payroll_completed"


def _label(run, attempt, started):
	"""Drafts say how far their review is. Everything else is named by the status itself."""
	if run["status"] != "drafts_generated":
		return LABELS[run["status"]]
	if attempt == "Failed":
		return "Submission failed"
	if not started:
		return LABELS["drafts_generated"]
	return "Under review" if run["held_count"] or run["failed"] else "Ready for submission"


def _attempts(company, period):
	"""{payroll entry: status of its last submission attempt}. A failure is over once a draft was made again."""
	return dict(frappe.db.sql(
		"""select p.payroll_entry, if(p.status = 'Failed' and exists(select 1 from `tabSalary Slip` s where s.payroll_entry = p.payroll_entry
				and s.docstatus = 0 and s.creation > p.completed_on), 'Corrected', p.status)
		from `tabPayroll Submission` p where p.company = %s and p.start_date = %s and p.end_date = %s order by p.creation""",
		(company, period["start"], period["end"])))


def _slip_rows(period, precision):
	lending = frappe.db.exists("DocType", "Loan Repayment") and frappe.db.exists("DocType", "Salary Slip Loan")
	unpaid = """(select count(*) from `tabSalary Slip Loan` l
		left join `tabLoan Repayment` lr on lr.name = l.loan_repayment_entry
		where l.parent = s.name and l.parenttype = 'Salary Slip' and l.total_payment > 0
		and ifnull(lr.docstatus, 0) != 1)""" if lending else "0"
	loan = "s.total_loan_repayment" if lending else "0"
	return [report_row(s, precision) for s in frappe.db.sql(
		f"""select s.name, s.employee, s.employee_name, s.docstatus, s.payroll_entry, s.start_date, s.end_date, s.gross_pay,
			s.total_deduction, {loan} as total_loan_repayment, s.net_pay,
			pe.docstatus as entry_docstatus, pe.st_managed, je.docstatus as accrual_docstatus,
			exists(select 1 from `tabGL Entry` gl where gl.voucher_type = 'Journal Entry'
				and gl.voucher_no = s.journal_entry and gl.is_cancelled = 0) as accrual_posted,
			{unpaid} as loans_without_repayment
		from `tabSalary Slip` s
		left join `tabPayroll Entry` pe on pe.name = s.payroll_entry
		left join `tabJournal Entry` je on je.name = s.journal_entry
		where s.company = %(company)s and s.start_date <= %(end)s and s.end_date >= %(start)s
		order by s.employee_name, s.name""",
		period, as_dict=True,
	)]


def _runs(period, live, precision):
	entries = frappe.db.sql(
		"""select pe.name, pe.docstatus, pe.status, pe.st_managed, pe.st_run_type, pe.start_date, pe.end_date, pe.creation, pe.st_failed,
			(select sum(a.debit_in_account_currency) from `tabJournal Entry Account` a
				join `tabJournal Entry` j on j.name = a.parent
				where j.docstatus = 1 and j.voucher_type in ('Bank Entry', 'Cash Entry')
				and a.reference_type = 'Payroll Entry' and a.reference_name = pe.name) as paid
		from `tabPayroll Entry` pe
		where pe.company = %(company)s and pe.docstatus < 2
			and pe.start_date <= %(end)s and pe.end_date >= %(start)s
		order by pe.creation""",
		period, as_dict=True,
	)
	runs = []
	for e in entries:
		rows = [r for r in live if r["payroll_entry"] == e.name]
		status = run_status(e, rows, e.paid, precision)
		runs.append({
			"name": e.name, "managed": bool(e.st_managed), "run_type": e.st_run_type or "Legacy",
			"start_date": str(e.start_date), "end_date": str(e.end_date), "created_on": str(e.creation),
			"failed": [{**f, "payroll_entry": e.name} for f in json.loads(e.st_failed or "[]")],
			"document_status": "Submitted" if e.docstatus else "Draft",
			"status": status, **totals(rows, precision),
		})
	return runs
