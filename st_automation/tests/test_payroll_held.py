"""Held-slip rules for payroll (negative net pay). No database; frappe is mocked.

Run (from the bench directory):
    env/bin/python -m unittest st_automation.tests.test_payroll_held -v
"""
import unittest

import frappe

from st_automation.payroll import reconcile


def setUpModule():
	frappe.local.flags = frappe._dict(in_test=True)
	frappe.local.lang = "en"


def slip(name, gross=30000, ded=0, loan=0, net=None, emp="E1"):
	net = gross - ded - loan if net is None else net
	return frappe._dict(name=name, employee=emp, employee_name=f"P {emp}", gross_pay=gross,
		total_deduction=ded, total_loan_repayment=loan, net_pay=net, docstatus=0, payroll_entry="PE", start_date="2026-11-01")


def rows_of(slips):
	return [reconcile.report_row(s) for s in slips]


class TestReportRows(unittest.TestCase):
	def test_small_deduction_is_payable(self):
		r = rows_of([slip("S1", ded=20)])[0]
		self.assertEqual((r["total_deduction"], r["net_pay"], r["issue"]), (20, 29980, None))

	def test_loan_repayment_counts_as_deduction(self):
		r = rows_of([slip("S1", ded=100, loan=400)])[0]
		self.assertEqual(r["total_deduction"], 500)
		self.assertEqual(r["net_pay"], 29500)

	def test_negative_net_is_held_with_loan_reason(self):
		r = rows_of([slip("S1", gross=50000, loan=60000)])[0]
		self.assertIn("negative", r["issue"])
		self.assertIn("loan repayment", r["issue"])

	def test_negative_net_without_loan_has_plain_reason(self):
		r = rows_of([slip("S1", ded=40000)])[0]
		self.assertEqual(r["issue"], "Net pay is negative")

	def test_zero_net_is_not_held(self):
		self.assertIsNone(rows_of([slip("S1", ded=30000)])[0]["issue"])

	def test_none_and_string_values_do_not_crash(self):
		s = slip("S1"); s.total_loan_repayment = None; s.total_deduction = "20"; s.net_pay = "29980"
		self.assertEqual(rows_of([s])[0]["net_pay"], 29980)


class TestReportTotals(unittest.TestCase):
	def test_held_excluded_from_sums_but_counted(self):
		rows = rows_of([slip("A", ded=20), slip("B", gross=50000, loan=60000, emp="E2"), slip("C", emp="E3")])
		t = reconcile.totals(rows)
		self.assertEqual(t["total_processed"], 3)
		self.assertEqual(t["held_count"], 1)
		self.assertEqual(t["total_gross"], 60000)
		self.assertEqual(t["total_deductions"], 20)
		self.assertEqual(t["total_net_payout"], 59980)

	def test_all_held(self):
		t = reconcile.totals(rows_of([slip("A", ded=99999)]))
		self.assertEqual((t["total_net_payout"], t["held_count"]), (0, 1))

	def test_empty(self):
		self.assertEqual(reconcile.totals([])["total_processed"], 0)


class TestStatusComesFromTheDocument(unittest.TestCase):
	def row(self, **values):
		return reconcile.report_row(frappe._dict({**slip("S1"), **values}))

	def test_docstatus_decides(self):
		self.assertEqual([self.row(docstatus=d)["status"] for d in (0, 1, 2)], ["Draft", "Submitted", "Cancelled"])

	def test_row_repeats_the_amounts_of_the_document(self):
		r = self.row(total_deduction=250, total_loan_repayment=1000, net_pay=28750)
		self.assertEqual((r["loan_repayment"], r["total_deduction"], r["net_pay"], r["held"]), (1000, 1250, 28750, False))

	def test_calculation_snapshot_follows_every_amount(self):
		snapshots = {reconcile.calculation_snapshot([self.row(**v)]) for v in (
			{}, {"gross_pay": 1}, {"total_deduction": 1}, {"total_loan_repayment": 1}, {"net_pay": 1}, {"docstatus": 1})}
		self.assertEqual(len(snapshots), 6)

	def test_submitted_slip_is_never_held(self):
		self.assertFalse(self.row(docstatus=1, net_pay=-5)["held"])

	def test_submitted_without_accrual_needs_attention(self):
		self.assertIn("accrual is missing", self.row(docstatus=1, entry_docstatus=1)["issue"])
		self.assertIn("accrual is missing", self.row(docstatus=1, entry_docstatus=1, accrual_docstatus=1, accrual_posted=0)["issue"])
		self.assertIsNone(self.row(docstatus=1, entry_docstatus=1, accrual_docstatus=1, accrual_posted=1)["issue"])


class TestRunStatus(unittest.TestCase):
	def status(self, rows, paid=0, entry_status="Submitted"):
		return reconcile.run_status(frappe._dict(status=entry_status), [{"status": s, "issue": i, "net_pay": n} for s, i, n in rows], paid)

	def test_every_combination(self):
		done, draft = ("Submitted", None, 100), ("Draft", None, 100)
		self.assertEqual(self.status([draft, ("Draft", "Net pay is negative", -5)]), "drafts_generated")
		self.assertEqual(self.status([done, draft]), "requires_attention")
		self.assertEqual(self.status([("Submitted", "no accrual", 100)]), "requires_attention")
		self.assertEqual(self.status([done, done]), "payroll_completed")
		self.assertEqual(self.status([done, done], paid=199.99), "payroll_completed")
		self.assertEqual(self.status([done, done], paid=200), "payment_completed")
		self.assertEqual(self.status([("Submitted", None, 0)]), "payroll_completed")
		self.assertEqual(self.status([]), "empty")
		self.assertEqual(self.status([], entry_status="Failed"), "failed")


if __name__ == "__main__":
	unittest.main()
