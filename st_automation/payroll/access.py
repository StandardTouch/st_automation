"""Role and company access for payroll. Every payroll endpoint goes through `require`."""
import frappe
from frappe.core.doctype.user_permission.user_permission import get_user_permissions

ROLES = {
	"view": {"HR User", "Payroll Manager", "HR Manager", "Accounts Manager", "System Manager"},
	"prepare": {"HR User", "Payroll Manager", "HR Manager", "System Manager"},
	"prepare_supplementary": {"Payroll Manager", "HR Manager", "System Manager"},
	"exclude": {"Payroll Manager", "HR Manager", "System Manager"},
	"submit": {"HR Manager", "System Manager"},
}

# A Company user permission can be limited to one document type; these are the ones payroll reads.
_APPLIES_TO = {None, "", "Employee", "Payroll Entry", "Salary Slip"}


def can(action, user=None):
	user = user or frappe.session.user
	return user == "Administrator" or bool(ROLES[action] & set(frappe.get_roles(user)))


def allowed_companies(user=None):
	"""Companies the user is limited to by User Permissions, or None when unrestricted."""
	rows = get_user_permissions(user or frappe.session.user).get("Company") or []
	names = {r.get("doc") for r in rows if r.get("applicable_for") in _APPLIES_TO}
	return names or None


def require(action, company=None):
	if not can(action):
		frappe.throw("You do not have permission to perform this action.", frappe.PermissionError)
	if company:
		require_company(company)


def require_company(company):
	allowed = allowed_companies()
	if allowed is not None and company not in allowed:
		frappe.throw("You do not have access to payroll of this company.", frappe.PermissionError)


def company_filter(company=None):
	"""Filter value for a list query: the requested company, or everything the user may see."""
	if company:
		require_company(company)
		return company
	allowed = allowed_companies()
	return ["in", sorted(allowed)] if allowed is not None else None
