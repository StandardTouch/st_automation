"""Document events for Payroll Entry and Salary Slip.

They run for Desk, REST, bulk actions and server code alike, also with `ignore_permissions`.
Documents of the payroll service change only through the service. Other documents keep their
native behaviour, except that submitting and discarding follow the payroll role matrix.
"""
import frappe

from st_automation.payroll import access
from st_automation.payroll.extensions import in_service


def refuse_managed(entry):
	frappe.throw(
		f"Payroll Entry {entry} is managed by HR Operations. Open Run Payroll there to change it.",
		title="Managed Payroll",
	)


def _is_managed(entry):
	return bool(entry and frappe.db.get_value("Payroll Entry", entry, "st_managed"))


def _entries(doc):
	"""Payroll entries this change concerns: the stored link and the new one."""
	if doc.doctype == "Payroll Entry":
		return {doc.name} if doc.get("st_managed") or _is_managed(doc.name) else set()
	stored = None if doc.is_new() else frappe.db.get_value("Salary Slip", doc.name, "payroll_entry")
	return {e for e in (doc.payroll_entry, stored) if _is_managed(e)}


def protect_managed(doc, method=None):
	"""validate, before_update_after_submit, before_cancel, on_trash"""
	if not in_service():
		for entry in _entries(doc):
			refuse_managed(entry)


def before_submit(doc, method=None):
	if in_service():
		return
	protect_managed(doc)
	access.require_document("submit", doc)


def before_discard(doc, method=None):
	if in_service():
		return
	protect_managed(doc)
	access.require_document("exclude", doc)
