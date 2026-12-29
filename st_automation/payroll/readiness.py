"""Who can work with company payroll, and what stands in the way. Read-only, without any amount.

Asks the same functions as the payroll endpoints, so the answer is what the user would really get.
"""
import frappe
from frappe.permissions import get_user_permissions
from frappe.utils import strip_html

from st_automation.payroll import access

OPERATIONS = ("view", "prepare", "exclude", "prepare_supplementary", "submit")
_ROLES = sorted(set().union(*(access.ROLES[o] for o in OPERATIONS)))


def rows(company=None, user=None):
	holders = frappe.get_all("Has Role", {"parenttype": "User", "role": ["in", _ROLES], **({"parent": user} if user else {})}, ["parent", "role"])
	enabled = set(frappe.get_all("User", {"enabled": 1, "name": ["not in", ["Administrator", "Guest"]]}, pluck="name"))
	roles = {}
	for h in holders:
		if h.parent in enabled:
			roles.setdefault(h.parent, set()).add(h.role)
	companies = [company] if company else frappe.get_all("Company", pluck="name", order_by="name")
	return [_row(name, sorted(roles[name]), c) for name in sorted(roles) for c in companies]


def _row(user, roles, company):
	limits = get_user_permissions(user)
	result, reasons = {}, []
	for operation in OPERATIONS:
		reason = _refusal(operation, company, user)
		result[operation] = "No" if reason else "Yes"
		if reason and reason not in reasons and access.can(operation, user):
			reasons.append(reason)
	own = frappe.db.get_value("Employee", {"user_id": user})
	employees = [p for p in limits.get("Employee") or [] if not p.get("applicable_for")]
	return {
		"user": user, "company": company, "roles": ", ".join(roles),
		"company_access": _names(limits, "Company") or "All companies",
		"employee_limits": ("Own employee record only" if {p.get("doc") for p in employees} == {own} else f"{len(employees)} employee record(s)") if employees else "None",
		"department_limits": _names(limits, "Department") or "None",
		"document_limits": "; ".join(sorted({
			f"{linked} for {p.applicable_for}" for linked, permissions in limits.items() for p in permissions if p.get("applicable_for")})) or "None",
		**result,
		"reason": " ".join(reasons) or ("" if "No" not in result.values() else "The payroll role does not include the other operations."),
		"recommendation": _recommendation(user, company, limits, employees, reasons),
	}


def _refusal(operation, company, user):
	try:
		access.require_payroll(operation, company, user=user)
	except frappe.PermissionError as e:
		return strip_html(str(e))
	finally:
		frappe.clear_messages()


def _names(limits, linked):
	return ", ".join(sorted({p.get("doc") for p in limits.get(linked) or [] if not p.get("applicable_for")}))


def _recommendation(user, company, limits, employees, reasons):
	if not reasons:
		return "None"
	companies = {p.get("doc") for p in limits.get("Company") or [] if not p.get("applicable_for")}
	if companies and company not in companies:
		return "None if this user should not work with this company. Otherwise review the Company User Permission."
	if employees:
		return (
			"Decide whether this user should run company payroll. If yes, review the Employee User Permission: limit it with "
			"'Applicable For' to the documents it is meant for, or remove it. This also widens what the user sees elsewhere, such as in HR lists."
		)
	return "Decide whether this user should run company payroll. If yes, review the User Permissions named in the reason."
