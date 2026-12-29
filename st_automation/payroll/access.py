"""Role, company and employee access for payroll. Every payroll endpoint goes through this file.

Two things are checked separately. The payroll role says what a user may do (`ROLES`). User
Permissions say for which records, with the native rule: a permission limited to one document type
("Applicable For") restricts that document type only, and never opens another one. An operation
therefore names the document types it reads or writes, and each of them must allow the company.
"""
import frappe
from frappe.permissions import get_allowed_docs_for_doctype, get_user_permissions, has_user_permission

ROLES = {
	"view": {"HR User", "Payroll Manager", "HR Manager", "Accounts Manager", "System Manager"},
	"prepare": {"HR User", "Payroll Manager", "HR Manager", "System Manager"},
	"prepare_supplementary": {"Payroll Manager", "HR Manager", "System Manager"},
	"exclude": {"Payroll Manager", "HR Manager", "System Manager"},
	"view_exclusions": {"Payroll Manager", "HR Manager", "Accounts Manager", "System Manager"},
	"submit": {"HR Manager", "System Manager"},
	"view_accounting": {"HR Manager", "Accounts Manager", "System Manager"},
	"view_loans": {"Payroll Manager", "HR Manager", "Accounts Manager", "System Manager", "Loan Manager"},
}

_READS = ("Employee", "Salary Structure", "Salary Structure Assignment", "Salary Slip", "Payroll Entry")
_CALCULATES_WITH = (*_READS, "Additional Salary", "Loan", "Payroll Exclusion")


def can(action, user=None):
	user = user or frappe.session.user
	return user == "Administrator" or bool(ROLES[action] & set(frappe.get_roles(user)))


def refuse(message="You do not have permission to perform this action."):
	frappe.throw(message, frappe.PermissionError)


def require(action, user=None):
	if not can(action, user):
		refuse()


def can_lend(doctype):
	"""Creating a Loan and paying it out are financial actions. No payroll role includes them: the
	native permission on the Lending document decides, as in Desk. Lending also reads the Loan."""
	return bool(frappe.db.exists("DocType", doctype)) and all(
		frappe.has_permission(d, p) for d, p in (("Loan", "read"), (doctype, "create"), (doctype, "submit")))


def require_lending(doctype):
	if not can_lend(doctype):
		refuse(f"This needs permission to create and submit {doctype} records in Lending, for example with the Loan Manager role.")


def allowed(linked, doctype, user=None):
	"""Names of `linked` (such as Company) the user is limited to when working with `doctype`.
	An empty list means there is no limit, as in Frappe."""
	return get_allowed_docs_for_doctype(get_user_permissions(user or frappe.session.user).get(linked) or [], doctype)


def filters(doctype, company=None, user=None):
	"""List filters with the effect of the user's User Permissions, for `get_all` and `count`.

	`get_list` is not used because it also asks for the native role permission, which payroll roles
	do not have on every document type.
	"""
	if company:
		require_company(company, doctype, user=user)
	out = [["company", "=", company]] if company else []
	# Frappe lets a record with an empty link pass, unless strict user permissions are on.
	empty = [] if frappe.get_system_settings("apply_strict_user_permissions") else [""]
	links = [(f.fieldname, f.options) for f in frappe.get_meta(doctype).get_link_fields() if not f.ignore_user_permissions]
	for field, linked in [("name", doctype), *links]:
		names = allowed(linked, doctype, user)
		if names:
			out.append([field, "in", [*names, *empty]])
	return out


def require_company(company, *doctypes, user=None):
	for doctype in doctypes:
		names = allowed("Company", doctype, user)
		if names and company not in names:
			refuse(f"You do not have access to {doctype} records of this company.")


def require_payroll(action, company, user=None):
	"""Access to the payroll of a whole company: its totals show the pay of every employee, so the
	user must be allowed to see all of them."""
	require(action, user)
	doctypes = _READS if action == "view" else _CALCULATES_WITH
	doctypes = [d for d in doctypes if frappe.db.exists("DocType", d)]
	require_company(company, *doctypes, user=user)
	hidden = any(
		len(limits) > 1 and frappe.db.count(d, limits) != frappe.db.count(d, {"company": company})
		for d in doctypes if d != "Loan"  # checked one by one when a slip is calculated
		for limits in [filters(d, company, user)]
	)
	# A permission for some employees also matters while they have no records of a document type yet.
	named = [["name", "in", names] for names in (allowed("Employee", d, user) for d in doctypes) if names]
	everyone = frappe.db.count("Employee", {"company": company})
	if hidden or (named and frappe.db.count("Employee", [["company", "=", company], *named]) != everyone):
		refuse(
			"Your current permissions limit access to specific employee records. Company payroll requires "
			"access to all applicable employees in the selected company. Contact your System Manager."
		)


def require_employees(employees, doctype):
	"""Creating a `doctype` for employees needs access to them, and to that document type for them."""
	employees = {e for e in employees if e}
	known = frappe.get_all("Employee", filters={"name": ["in", list(employees)]}, fields=["name", "company"]) if employees else []
	limits, names = filters("Employee"), allowed("Employee", doctype)
	visible = set(frappe.get_all("Employee", filters=[["name", "in", [e.name for e in known]], *limits], pluck="name")) if known and limits else None
	if any((visible is not None and e.name not in visible) or (names and e.name not in names) for e in known):
		refuse(f"You do not have access to {doctype} records of this employee.")
	for company in {e.company for e in known}:
		require_company(company, doctype)


def require_document(action, doc):
	"""Role, and the native User Permission check on one document."""
	require(action)
	if not has_user_permission(doc, frappe.session.user):
		refuse(f"You do not have access to this {doc.doctype}.")


def require_loan(action, name):
	"""An employee loan the user may work with. Loans of customers and others are never payroll."""
	require(action)
	doc = frappe.get_doc("Loan", name) if frappe.db.exists("Loan", name) else None
	if not doc or doc.applicant_type != "Employee" or doc.docstatus == 2:
		refuse("This is not an employee loan you can open here.")
	require_document(action, doc)
	# Applicant is a dynamic link, which native User Permissions do not look at.
	require_employees([doc.applicant], "Loan")
	return doc
