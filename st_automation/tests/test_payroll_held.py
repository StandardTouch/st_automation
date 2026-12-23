"""Held-slip rules for payroll (negative net pay). No database; frappe is mocked.

Run (from the bench directory):
    env/bin/python -m unittest st_automation.tests.test_payroll_held -v
"""
import unittest
from unittest import mock

import frappe

from st_automation.api import payroll


def setUpModule():
	frappe.local.flags = frappe._dict(in_test=True)
	frappe.local.lang = "en"


def slip(name, gross=30000, ded=0, loan=0, net=None, emp="E1"):
	net = gross - ded - loan if net is None else net
	return frappe._dict(name=name, employee=emp, employee_name=f"P {emp}", gross_pay=gross,
		total_deduction=ded, total_loan_repayment=loan, net_pay=net, docstatus=0, payroll_entry="PE", start_date="2026-11-01")


class TestReportRows(unittest.TestCase):
	def test_small_deduction_is_payable(self):
		r = payroll._report_rows([slip("S1", ded=20)])[0]
		self.assertEqual((r["total_deduction"], r["net_pay"], r["issue"]), (20, 29980, None))

	def test_loan_repayment_counts_as_deduction(self):
		r = payroll._report_rows([slip("S1", ded=100, loan=400)])[0]
		self.assertEqual(r["total_deduction"], 500)
		self.assertEqual(r["net_pay"], 29500)

	def test_negative_net_is_held_with_loan_reason(self):
		r = payroll._report_rows([slip("S1", gross=50000, loan=60000)])[0]
		self.assertIn("negative", r["issue"])
		self.assertIn("loan repayment", r["issue"])

	def test_negative_net_without_loan_has_plain_reason(self):
		r = payroll._report_rows([slip("S1", ded=40000)])[0]
		self.assertEqual(r["issue"], "Net pay is negative")

	def test_zero_net_is_not_held(self):
		self.assertIsNone(payroll._report_rows([slip("S1", ded=30000)])[0]["issue"])

	def test_none_and_string_values_do_not_crash(self):
		s = slip("S1"); s.total_loan_repayment = None; s.total_deduction = "20"; s.net_pay = "29980"
		self.assertEqual(payroll._report_rows([s])[0]["net_pay"], 29980)


class TestReportTotals(unittest.TestCase):
	def test_held_excluded_from_sums_but_counted(self):
		rows = payroll._report_rows([slip("A", ded=20), slip("B", gross=50000, loan=60000, emp="E2"), slip("C", emp="E3")])
		t = payroll._report_totals(rows)
		self.assertEqual(t["total_processed"], 3)
		self.assertEqual(t["held_count"], 1)
		self.assertEqual(t["total_gross"], 60000)
		self.assertEqual(t["total_deductions"], 20)
		self.assertEqual(t["total_net_payout"], 59980)

	def test_all_held(self):
		t = payroll._report_totals(payroll._report_rows([slip("A", ded=99999)]))
		self.assertEqual((t["total_net_payout"], t["held_count"]), (0, 1))

	def test_empty(self):
		self.assertEqual(payroll._report_totals([])["total_processed"], 0)


class TestSubmitHoldsNegative(unittest.TestCase):
	def _run(self, slips, mail=False):
		entry = frappe._dict(docstatus=0, name="PE", start_date="2026-11-01", end_date="2026-11-30", company="C")
		by = {s.name: s for s in slips}
		for s in slips:
			s.submit = mock.Mock(); s.flags = frappe._dict(); s.earnings = []; s.deductions = []; s.loans = []
		def get_doc(dt, name=None):
			if dt == "Payroll Entry": return entry
			if dt == "Salary Slip": return by[name]
			return frappe._dict(personal_email=f"{name}@x.com" if mail else None, company_email=None)
		def get_all(dt, **kw):
			return [s.name for s in slips] if kw.get("filters", {}).get("payroll_entry") == "PE" else []
		fake = mock.MagicMock()
		fake.db.exists.return_value = True
		fake.get_doc.side_effect = get_doc
		fake.get_all.side_effect = get_all
		self.fake = fake
		with mock.patch.object(payroll, "frappe", fake), mock.patch.object(payroll, "_assert_hr_admin"), \
			mock.patch.object(payroll, "get_hr_manager_emails", return_value=[]):
			return payroll.submit_payroll("PE")

	def test_good_slips_submit_held_stays_draft(self):
		good, bad = slip("G", emp="E1"), slip("B", gross=1000, loan=5000, emp="E2")
		res = self._run([good, bad])
		good.submit.assert_called_once(); bad.submit.assert_not_called()
		self.assertEqual(res["status"], "success")
		self.assertEqual(res["data"]["submitted"], 1)
		self.assertEqual([h["salary_slip"] for h in res["data"]["held"]], ["B"])
		self.assertIn("held", res["message"])

	def test_all_held_submits_nothing_and_errors(self):
		bad = slip("B", gross=1000, loan=5000)
		res = self._run([bad])
		bad.submit.assert_not_called()
		self.assertEqual(res["status"], "error")
		self.assertIn("negative net pay", res["message"])

	def test_only_payable_employees_are_emailed(self):
		good, bad = slip("G", emp="E1"), slip("B", gross=1000, loan=5000, emp="E2")
		self._run([good, bad], mail=True)
		sent = [c.kwargs["recipients"] for c in self.fake.sendmail.call_args_list]
		self.assertEqual(sent, [["E1@x.com"]])

	def test_other_submit_failure_blocks_entry_even_with_held(self):
		good, bad = slip("G", emp="E1"), slip("B", gross=1000, loan=5000, emp="E2")
		slips = [good, bad]
		def run_with_failure():
			entry = frappe._dict(docstatus=0, name="PE", start_date="2026-11-01", end_date="2026-11-30", company="C")
			for s_ in slips:
				s_.submit = mock.Mock(); s_.flags = frappe._dict(); s_.earnings = []; s_.deductions = []; s_.loans = []
			good.submit.side_effect = Exception("boom")
			by = {s_.name: s_ for s_ in slips}
			fake = mock.MagicMock(); fake.db.exists.return_value = True
			fake.get_doc.side_effect = lambda dt, name=None: entry if dt == "Payroll Entry" else by[name]
			fake.get_all.side_effect = lambda dt, **kw: [s_.name for s_ in slips] if kw.get("filters", {}).get("payroll_entry") == "PE" else []
			with mock.patch.object(payroll, "frappe", fake), mock.patch.object(payroll, "_assert_hr_admin"):
				return payroll.submit_payroll("PE")
		res = run_with_failure()
		self.assertEqual(res["status"], "error")
		self.assertIn("not submitted", res["message"])

	def test_many_held_slips(self):
		slips = [slip(f"H{i}", gross=1000, loan=5000, emp=f"E{i}") for i in range(60)] + [slip("G", emp="EG")]
		res = self._run(slips)
		self.assertEqual(res["data"]["submitted"], 1)
		self.assertEqual(len(res["data"]["held"]), 60)
		self.assertTrue(all(s.submit.call_count == 0 for s in slips if s.name != "G"))


if __name__ == "__main__":
	unittest.main()
