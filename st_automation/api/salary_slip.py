import frappe

def before_save(doc, method):
	"""
	Removes the Interest component from Salary Slip if its amount is 0.
	This ensures it doesn't show up in the Print Format for 0% interest loans.
	"""
	if hasattr(doc, "deductions") and doc.deductions:
		new_deductions = []
		for d in doc.deductions:
			# If it's an interest component and amount is 0, skip it
			if "Interest" in str(d.salary_component) and d.amount == 0:
				continue
			new_deductions.append(d)
		doc.deductions = new_deductions


def block_overlapping_slip(doc, method=None):
	"""BUG-04: one employee, one slip per period. Applies to Desk-created Payroll Entries too."""
	if not (doc.employee and doc.start_date and doc.end_date):
		return
	clash = frappe.db.sql(
		"""select name from `tabSalary Slip`
		where employee = %s and docstatus < 2 and name != %s
		  and start_date <= %s and end_date >= %s limit 1""",
		(doc.employee, doc.name or "", doc.end_date, doc.start_date),
	)
	if clash:
		frappe.throw(
			f"{doc.employee} already has salary slip {clash[0][0]} overlapping {doc.start_date} to {doc.end_date}. "
			"Cancel it first or choose a period that does not overlap.",
			title="Overlapping Salary Slip",
		)


def block_overlapping_payroll_entry(doc, method=None):
	"""BUG-04: reject a Desk-created Payroll Entry whose period partly overlaps another run.
	The exact same period is allowed (resume / filtered runs)."""
	if not (doc.company and doc.start_date and doc.end_date):
		return
	clash = frappe.db.sql(
		"""select name, start_date, end_date from `tabPayroll Entry`
		where company = %s and docstatus < 2 and name != %s
		  and start_date <= %s and end_date >= %s
		  and not (start_date = %s and end_date = %s) limit 1""",
		(doc.company, doc.name or "", doc.end_date, doc.start_date, doc.start_date, doc.end_date),
	)
	if clash:
		frappe.throw(
			f"This period overlaps Payroll Entry {clash[0][0]} ({clash[0][1]} to {clash[0][2]}). "
			"Cancel or complete that run first to avoid duplicate salary slips.",
			title="Overlapping Payroll Period",
		)
