"""Records of employees left out of a payroll period (DocType Payroll Exclusion)."""
import frappe
from frappe.utils import getdate, now_datetime

from st_automation.payroll import access
from st_automation.stautomation.doctype.payroll_exclusion.payroll_exclusion import OPEN

DOCTYPE = "Payroll Exclusion"


def reasons():
	return frappe.get_meta(DOCTYPE).get_field("reason").options.split("\n")


def open_in(company, start_date, end_date):
	"""{employee: open exclusion} of a period."""
	rows = frappe.get_all(DOCTYPE, filters={
		"company": company, "start_date": getdate(start_date), "end_date": getdate(end_date), "status": ["in", OPEN],
	}, fields=["name", "employee", "status", "stage", "reason", "remarks", "excluded_by", "excluded_on", "payroll_entry", "salary_slip", "supplementary_entry", "supplementary_slip"])
	return {r.employee: r for r in rows}


def visible(row):
	"""An open exclusion as the session user may see it. Remarks can be personal."""
	if not row:
		return None
	fields = ["name", "status", "stage", "reason", "excluded_on"]
	if access.can("view_exclusions"):
		fields += ["remarks", "excluded_by"]
	return {f: row[f] for f in fields}


def create(**values):
	doc = frappe.get_doc({"doctype": DOCTYPE, "status": "Excluded", "excluded_by": frappe.session.user, "excluded_on": now_datetime(), **values})
	return doc.insert(ignore_permissions=True)


def update(name, **values):
	doc = frappe.get_doc(DOCTYPE, name, for_update=True)
	doc.update(values)
	return doc.save(ignore_permissions=True)


def supplementary_drafted(entry):
	"""A draft is not a payment: the exclusion stays open until official submission."""
	slips = dict(frappe.get_all("Salary Slip", {"payroll_entry": entry.name, "docstatus": 0}, ["employee", "name"], as_list=True))
	for employee, row in open_in(entry.company, entry.start_date, entry.end_date).items():
		if employee in slips:
			update(row.name, status="Supplementary Drafted", supplementary_entry=entry.name, supplementary_slip=slips[employee],
				supplementary_by=frappe.session.user, supplementary_on=now_datetime())


def resolve(entry, slips, submission):
	"""Close the exclusions of employees whose supplementary salary slip was submitted. {employee: slip}"""
	for employee, row in open_in(entry.company, entry.start_date, entry.end_date).items():
		if employee in slips and row.supplementary_entry == entry.name:
			update(row.name, status="Resolved", supplementary_slip=slips[employee], submission=submission, resolved_by=frappe.session.user, resolved_on=now_datetime())


def refuse_excluded(doc, method=None):
	"""Salary Slip validate: a native Payroll Entry or a slip made in Desk must not pay somebody who
	was left out here."""
	from st_automation.payroll.extensions import in_service

	if in_service() or not doc.is_new() or not (doc.employee and doc.start_date and doc.end_date):
		return
	name = frappe.db.get_value(DOCTYPE, {
		"employee": doc.employee, "status": ["in", OPEN], "start_date": ["<=", doc.end_date], "end_date": [">=", doc.start_date]})
	if name:
		frappe.throw(f"{doc.employee} is excluded from this payroll period ({name}). Re-include the employee in HR Operations first.", title="Excluded from Payroll")


def history(company, start_date, end_date, employee):
	"""Everything that happened to one employee in one period, oldest first."""
	period = {"company": company, "employee": employee, "start_date": getdate(start_date), "end_date": getdate(end_date)}
	events = []

	def add(on, by, event, **details):
		if on:
			events.append({"on": str(on), "by": by, "event": event, **details})

	for x in frappe.get_all(DOCTYPE, filters=period, fields=["*"]):
		add(x.excluded_on, x.excluded_by, "Excluded", exclusion=x.name, reason=x.reason, remarks=x.remarks, stage=x.stage, salary_slip=x.salary_slip, payroll_entry=x.payroll_entry, status=x.status)
		add(x.reincluded_on, x.reincluded_by, "Re-included", exclusion=x.name, salary_slip=x.replacement_slip)
		add(x.supplementary_on, x.supplementary_by, "Supplementary draft prepared", exclusion=x.name, salary_slip=x.supplementary_slip, payroll_entry=x.supplementary_entry)
		add(x.resolved_on, x.resolved_by, "Paid through supplementary payroll", exclusion=x.name, salary_slip=x.supplementary_slip, payroll_entry=x.supplementary_entry, submission=x.submission)
	for s in frappe.get_all("Salary Slip", filters=period, fields=["name", "docstatus", "creation", "owner", "modified", "modified_by", "payroll_entry", "net_pay"]):
		add(s.creation, s.owner, "Salary slip prepared", salary_slip=s.name, payroll_entry=s.payroll_entry, net_pay=s.net_pay)
		if s.docstatus == 2:
			add(s.modified, s.modified_by, "Salary slip cancelled", salary_slip=s.name, payroll_entry=s.payroll_entry)
	order = ("Salary slip cancelled", "Excluded", "Re-included")
	return sorted(events, key=lambda e: (e["on"], order.index(e["event"]) if e["event"] in order else 9))
