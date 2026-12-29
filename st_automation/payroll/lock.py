"""One payroll operation per company at a time, across every web and worker process.

Uses a MariaDB named lock. The database owns it, so it works with several application
servers, is kept when something commits half way, and is released by the server itself
if the process or its connection dies. A lock row would need a commit to be visible
and a timeout to be recovered, and FOR UPDATE would be lost at the first commit.
"""
import hashlib
from contextlib import contextmanager

import frappe


class PayrollLocked(frappe.ValidationError):
	http_status_code = 409


def _name(company):
	# Named locks are global to the database server: include the site's database.
	return "st_payroll_" + hashlib.sha1(f"{frappe.conf.db_name}|{company}".encode()).hexdigest()


def is_locked(company):
	return bool(frappe.db.sql("select is_used_lock(%s)", _name(company))[0][0])


@contextmanager
def payroll_lock(company):
	"""Hold the lock for one unit of work. The caller commits inside the block."""
	if frappe.db.sql("select get_lock(%s, 0)", _name(company))[0][0] != 1:
		frappe.throw(
			f"Payroll for {company.removesuffix(' (start)')} is already being processed. Wait for it to finish, then refresh.",
			PayrollLocked,
		)
	try:
		# Start a new snapshot: this transaction may have begun before the previous holder committed.
		frappe.db.commit()
		yield
	except BaseException:
		frappe.db.rollback()
		raise
	finally:
		frappe.db.sql("select release_lock(%s)", _name(company))
