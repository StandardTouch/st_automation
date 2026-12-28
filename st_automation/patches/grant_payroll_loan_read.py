from st_automation.setup import setup_loan_read, setup_roles


def execute():
	"""Payroll preparation reads employee loans; see setup_loan_read."""
	setup_roles()
	setup_loan_read()
