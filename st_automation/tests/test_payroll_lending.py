"""Creating and disbursing employee loans: the permission comes from Lending, never from payroll.

Destructive, see test_payroll_integration.
"""
from unittest import mock

import frappe
from frappe.utils import add_days, flt, nowdate

from st_automation.api import payroll as api
from st_automation.tests import payroll_fixtures as fx
from st_automation.tests.payroll_fixtures import COMPANY, OTHER, PRODUCT, PayrollCase, as_user

setUpModule = fx.set_up_module

PAYROLL_ONLY = ("hr_user", "payroll", "hr", "accounts")


class TestLending(PayrollCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(fx.restore_access)
		self.a = fx.employee("A")
		frappe.db.commit()

	def counts(self):
		frappe.db.rollback()
		return [frappe.db.count(d) for d in ("Loan", "Loan Disbursement", "Loan Repayment Schedule", "GL Entry")]

	def create(self, **over):
		return api.create_loan_and_disburse(**{"employee": self.a, "amount": 12000, "tenure_months": 12, "loan_product": PRODUCT, **over})

	def sanctioned(self):
		with as_user("payroll"):
			r = self.create(disburse=0)
		self.assertEqual(r["status"], "success", r["message"])
		# Also on an interest-free loan: Lending needs it to book penalties.
		self.assertTrue(frappe.db.get_value("Loan", r["data"]["loan_name"], "cost_center"))
		return r["data"]["loan_name"]

	def denied(self, call):
		with self.assertRaises(frappe.PermissionError):
			call()

	def test_payroll_roles_can_neither_create_nor_disburse(self):
		fx.set_roles("payroll", "HR User", "Loan Manager")  # HRMS asks for read access to the employee
		loan = self.sanctioned()
		fx.restore_access()
		before = self.counts()
		for user in (*PAYROLL_ONLY, "nobody"):
			with as_user(user), self.subTest(user):
				self.denied(lambda: self.create())
				self.denied(lambda: self.create(disburse=0))
				self.denied(lambda: api.disburse_loan(loan))
		self.assertEqual(self.counts(), before)

	def test_system_manager_needs_the_lending_role_as_in_desk(self):
		"""Lending lets a System Manager create disbursements but not read loans, so Desk refuses too."""
		fx.set_roles("payroll", "HR User", "Loan Manager")  # HRMS asks for read access to the employee
		loan = self.sanctioned()
		with as_user("system"):
			self.denied(lambda: self.create())
			self.denied(lambda: api.disburse_loan(loan))
			self.denied(lambda: frappe.get_doc({"doctype": "Loan Disbursement", "against_loan": loan, "company": COMPANY,
				"applicant_type": "Employee", "applicant": self.a, "disbursed_amount": 12000, "disbursement_date": nowdate()}).insert())
		frappe.db.rollback()
		fx.set_roles("system", "System Manager", "Loan Manager")
		with as_user("system"):
			r = api.disburse_loan(loan)
		self.assertEqual(r["status"], "success", r["message"])

	def test_loan_manager_keeps_both_workflows(self):
		for roles in (("HR User", "Loan Manager"), ("HR Manager", "Loan Manager")):
			fx.set_roles("payroll", *roles)
			with as_user("payroll"), self.subTest(roles):
				r = self.create()
				self.assertEqual(r["status"], "success", r["message"])
				self.check_paid(r["data"]["loan_name"], r["data"]["disbursement_name"])
			loan = self.sanctioned()
			self.assertEqual(frappe.db.get_value("Loan", loan, "status"), "Sanctioned")
			with as_user("payroll"):
				r = api.disburse_loan(loan)
				self.assertEqual(r["status"], "success", r["message"])
				self.check_paid(loan, r["data"]["disbursement_name"])
				again = api.disburse_loan(loan)
			self.assertEqual(again["status"], "error")
			self.assertEqual(frappe.db.count("Loan Disbursement", {"against_loan": loan}), 1)

	def check_paid(self, loan, disbursement):
		frappe.db.rollback()
		doc = frappe.get_doc("Loan", loan)
		self.assertEqual((doc.docstatus, doc.status, flt(doc.disbursed_amount), doc.owner), (1, "Disbursed", 12000, "stpt_payroll@example.com"))
		product = frappe.get_doc("Loan Product", PRODUCT)
		self.assertEqual((doc.loan_account, doc.interest_income_account), (product.loan_account, product.interest_income_account))
		gl = frappe.get_all("GL Entry", {"voucher_no": disbursement, "is_cancelled": 0}, ["account", "debit", "credit"])
		self.assertEqual(sum(g.debit for g in gl), 12000)
		self.assertEqual({g.account for g in gl if g.debit}, {product.loan_account})

	def test_role_that_may_create_but_not_disburse(self):
		fx.set_roles("payroll", "HR User", "Loan Manager")
		loan = self.sanctioned()
		real = frappe.has_permission
		only_loan = lambda doctype, *a, **k: doctype != "Loan Disbursement" and real(doctype, *a, **k)  # noqa: E731
		before = self.counts()
		with as_user("payroll"), mock.patch.object(frappe, "has_permission", only_loan):
			self.denied(lambda: self.create())
			self.denied(lambda: api.disburse_loan(loan))
		self.assertEqual(self.counts(), before)

	def test_failed_disbursement_leaves_no_loan_and_says_so(self):
		from lending.loan_management.doctype.loan_disbursement.loan_disbursement import LoanDisbursement

		fx.set_roles("payroll", "HR User", "Loan Manager")  # HRMS asks for read access to the employee
		loan = self.sanctioned()
		before = self.counts()
		boom = mock.patch.object(LoanDisbursement, "make_gl_entries", side_effect=frappe.ValidationError("No bank account"))
		silent = mock.patch.object(LoanDisbursement, "make_gl_entries")  # submitted, but nothing in the ledger
		for broken in (boom, silent):
			with as_user("payroll"), broken, self.subTest(broken.kwargs):
				r = self.create()
				self.assertEqual(r["status"], "error")
				self.assertIn("Nothing was saved", r["message"])
				frappe.db.commit()  # Frappe commits after an answer without an exception
				self.assertEqual(self.counts(), before)
				r = api.disburse_loan(loan)
				self.assertEqual(r["status"], "error")
				self.assertIn("was not disbursed", r["message"])
				frappe.db.commit()
				self.assertEqual(self.counts(), before)
		self.assertEqual(frappe.db.get_value("Loan", loan, "status"), "Sanctioned")

	def test_without_loan_accounting_no_ledger_is_expected(self):
		frappe.db.set_value("Company", COMPANY, "enable_loan_accounting", 0)
		self.addCleanup(lambda: (frappe.db.set_value("Company", COMPANY, "enable_loan_accounting", 1), frappe.db.commit()))
		frappe.clear_cache()
		fx.set_roles("payroll", "HR User", "Loan Manager")  # HRMS asks for read access to the employee
		with as_user("payroll"):
			r = self.create()
		self.assertEqual(r["status"], "success", r["message"])
		self.assertEqual(frappe.db.count("GL Entry", {"voucher_no": r["data"]["disbursement_name"]}), 0)

	def test_company_employee_and_loan_must_belong_together(self):
		fx.set_roles("payroll", "HR User", "Loan Manager")  # HRMS asks for read access to the employee
		other = fx.employee("Other", company=OTHER)
		b = fx.employee("B")
		loan = self.sanctioned()
		before = self.counts()
		product = frappe.get_doc("Loan Product", PRODUCT).as_dict()
		with as_user("payroll"):
			for over, text in (
				({"employee": other}, "belongs to"), ({"employee": other, "loan_product": None}, "Create a term loan"),
				({"employee": "NOBODY"}, "not found"), ({"amount": 0}, "greater than zero"),
				({"disbursement_date": add_days(nowdate(), 1)}, "future"),
			):
				r = self.create(**over)
				self.assertEqual(r["status"], "error")
				self.assertIn(text, r["message"])
			self.assertIn("future", api.disburse_loan(loan, add_days(nowdate(), 1))["message"])
		self.allow("payroll", "Employee", b)
		with as_user("payroll"):
			self.denied(lambda: self.create())
			self.denied(lambda: api.disburse_loan(loan))
		frappe.db.delete("User Permission", {"user": "stpt_payroll@example.com"})
		self.allow("payroll", "Company", OTHER, "Loan Disbursement")
		with as_user("payroll"):
			self.denied(lambda: self.create())
			self.denied(lambda: api.disburse_loan(loan))
		self.assertEqual(self.counts(), before)
		# Masters are not changed on the way.
		self.assertEqual(frappe.get_doc("Loan Product", PRODUCT).as_dict(), product)
