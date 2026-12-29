from st_automation.payroll import readiness


def execute(filters=None):
	filters = filters or {}
	columns = [
		{"fieldname": "user", "label": "User", "fieldtype": "Link", "options": "User", "width": 200},
		{"fieldname": "company", "label": "Company", "fieldtype": "Link", "options": "Company", "width": 170},
		{"fieldname": "roles", "label": "Payroll Roles", "fieldtype": "Data", "width": 200},
		{"fieldname": "company_access", "label": "Company Access", "fieldtype": "Data", "width": 170},
		{"fieldname": "employee_limits", "label": "Employee Restrictions", "fieldtype": "Data", "width": 180},
		{"fieldname": "department_limits", "label": "Department Restrictions", "fieldtype": "Data", "width": 160},
		{"fieldname": "document_limits", "label": "Document-specific Restrictions", "fieldtype": "Data", "width": 220},
		*({"fieldname": o, "label": label, "fieldtype": "Data", "width": 110} for o, label in zip(readiness.OPERATIONS, ("View", "Prepare", "Exclude", "Supplementary", "Submit"), strict=True)),
		{"fieldname": "reason", "label": "Why Refused", "fieldtype": "Small Text", "width": 420},
		{"fieldname": "recommendation", "label": "Recommended Action (administrator decides)", "fieldtype": "Small Text", "width": 480},
	]
	return columns, readiness.rows(filters.get("company"), filters.get("user"))
