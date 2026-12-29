"""The one check for payroll periods, used by every payroll operation."""
import frappe
from frappe.utils import add_months, formatdate, get_first_day, get_last_day, getdate, nowdate


def month(start_date, end_date):
	"""Return (start, end) as dates, or refuse: one full calendar month, not later than next month."""
	try:
		start, end = (getdate(d) if d else None for d in (start_date, end_date))
	except Exception:
		start = end = None
	if not start or not end:
		frappe.throw("Enter a valid start and end date for the payroll period.")
	if end < start:
		frappe.throw("The payroll period ends before it starts.")
	if start != get_first_day(start) or end != get_last_day(start):
		frappe.throw(
			f"Payroll runs for one full calendar month. Use {get_first_day(start)} to {get_last_day(start)}."
		)
	latest = get_first_day(add_months(nowdate(), 1))
	if start > latest:
		frappe.throw(
			f"Payroll can be prepared for past months, this month and next month only (up to {formatdate(latest, 'MMMM yyyy')}). "
			"Salaries, attendance and loans of later months will still change."
		)
	return start, end
