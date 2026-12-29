"""Loan amounts on draft salary slips, against amounts worked out here from the loan terms.

The expected figures never come from Lending: the instalment is the annuity formula, and a penalty is
the yearly rate on the unpaid instalment for each overdue day that has passed.
"""
from decimal import ROUND_HALF_EVEN, Decimal

import frappe
from frappe.utils import add_months, date_diff

from st_automation.payroll import extensions
from st_automation.tests import payroll_fixtures as fx
from st_automation.tests.payroll_fixtures import COMPANY, PayrollCase, as_user

setUpModule = fx.set_up_module

TODAY = "2026-06-15"
MONTH = ("2026-06-01", "2026-06-30")


def cents(value):
	return Decimal(str(value)).quantize(Decimal("0.01"), ROUND_HALF_EVEN)


def instalment(amount=120000, periods=12, yearly=12):
	"""Annuity, rounded to a whole rupee as the test product asks."""
	rate = Decimal(yearly) / 1200
	growth = (1 + rate) ** periods
	return (Decimal(amount) * rate * growth / (growth - 1)).quantize(Decimal(1), ROUND_HALF_EVEN)


def penalty(unpaid, days, yearly=24):
	return days * cents(Decimal(unpaid) * yearly / 36500)


class TestLoanAmounts(PayrollCase):
	accounting = 1

	def setUp(self):
		clock = fx.today_is(TODAY)
		clock.__enter__()
		self.addCleanup(clock.__exit__, None, None, None)
		super().setUp()
		frappe.db.set_value("Company", COMPANY, "enable_loan_accounting", self.accounting)
		frappe.db.commit()
		frappe.clear_cache()
		self.addCleanup(self.restore)
		self.period = MONTH
		self.person = fx.employee("Borrower")

	def restore(self):
		frappe.db.set_value("Company", COMPANY, "enable_loan_accounting", 1)
		frappe.db.commit()

	def check(self, expected, period=None):
		"""Draft, compare every place that shows the amount, and prove Lending is unchanged."""
		before = fx.fingerprint()
		row = self.generate(period)["rows"][0]
		self.assertEqual(before, fx.fingerprint())
		slip = frappe.get_doc("Salary Slip", row["salary_slip"])
		stored = {cents(v) for v in (slip.st_projected_loan, slip.total_loan_repayment, row["loan_repayment"], sum(l.total_payment for l in slip.loans))}
		self.assertEqual(stored, {cents(expected)})
		self.assertEqual(cents(slip.net_pay), cents(49500 - expected))
		self.assertEqual(cents(row["net_pay"]), cents(slip.net_pay))
		return slip

	def test_instalment_due_before_on_and_after_the_run_date(self):
		emi = instalment()
		for due, count, late in (
			("2026-06-10", 1, 5), ("2026-06-14", 1, 1), (TODAY, 1, 0), ("2026-06-16", 1, 0),
			("2026-06-22", 1, 0), ("2026-06-30", 1, 0), ("2026-07-01", 0, 0), ("2026-05-10", 2, None),
		):
			with self.subTest(due):
				fx.reset()
				self.person = fx.employee("Borrower")
				fx.loan(self.person, first_due=due)
				days = [late] if late is not None else [date_diff(TODAY, due), date_diff(TODAY, add_months(due, 1))]
				self.check(emi * count + sum(penalty(emi, d) for d in days))

	def test_result_is_the_same_when_the_scheduler_did_not_run(self):
		emi = instalment()
		fx.loan(self.person, first_due="2026-06-10", posted=False)
		self.check(emi + penalty(emi, 5))

	def test_scheduler_behind_for_two_instalments(self):
		emi = instalment()
		fx.loan(self.person, first_due="2026-04-20", posted=False)
		late = [date_diff(TODAY, d) for d in ("2026-04-20", "2026-05-20")]
		self.check(emi * 3 + sum(penalty(emi, d) for d in late))  # the third falls on 20 June

	def test_next_month_includes_both_instalments_but_no_future_penalty(self):
		emi = instalment()
		fx.loan(self.person, first_due="2026-06-10")
		self.check(emi * 2 + penalty(emi, 5), ("2026-07-01", "2026-07-31"))

	def test_native_hrms_would_charge_the_future_penalty_days(self):
		"""The reason for NoFuturePenalty: 15 more days, up to the end of the month, as if nobody paid."""
		emi = instalment()
		fx.loan(self.person, first_due="2026-06-10")
		native = self.native_slip(self.person).insert()
		native.set("loans", [])
		native.save()
		self.assertEqual(cents(native.total_loan_repayment), emi + penalty(emi, 20))
		frappe.db.rollback()
		self.check(emi + penalty(emi, 5))

	def test_past_month_stops_at_its_end(self):
		emi = instalment()
		fx.loan(self.person, first_due="2026-05-10")
		# Penalty for the 21 overdue days up to 30 May is due by the 31st.
		self.check(emi + penalty(emi, date_diff("2026-05-31", "2026-05-10")), ("2026-05-01", "2026-05-31"))

	def test_several_loans_with_different_terms(self):
		total = 0
		for amount, periods, due, count, late in ((60000, 6, "2026-06-10", 1, 5), (90000, 24, "2026-06-30", 1, 0), (24000, 12, "2026-07-05", 0, 0)):
			fx.loan(self.person, amount, periods, first_due=due)
			total += instalment(amount, periods) * count + penalty(instalment(amount, periods), late)
		slip = self.check(total)
		self.assertEqual(len(slip.loans), 2)

	def test_partial_repayment_of_an_overdue_instalment(self):
		emi, paid = instalment(), 4000
		loan = fx.loan(self.person, first_due="2026-06-14")
		self.repay(loan, paid)
		# One overdue day at the full instalment has passed. The rest depends on what is still unpaid.
		self.check(emi + penalty(emi, 1) - paid)

	def test_instalment_paid_in_full_leaves_nothing_due(self):
		loan = fx.loan(self.person, first_due="2026-06-15")
		self.repay(loan, float(instalment()))
		self.generate()
		self.assertEqual(frappe.db.get_value("Salary Slip", {"employee": self.person}, ["st_projected_loan", "net_pay"]), (0, 49500))

	def test_two_repayment_schedules_after_a_second_disbursement(self):
		"""Lending replaces the schedule at the second payout. Only instalments of the active one count."""
		loan = fx.loan(self.person, 60000, 12, first_due="2026-06-20", sanctioned=120000)
		fx.disburse(loan, 60000, "2026-06-15", "2026-06-20")
		active = frappe.get_all("Loan Repayment Schedule", {"loan": loan, "docstatus": 1, "status": "Active"}, ["name", "disbursed_amount"])
		due = sum(Decimal(str(r.total_payment)) for s in active for r in frappe.get_all(
			"Repayment Schedule", {"parent": s.name, "payment_date": ["<=", MONTH[1]]}, ["total_payment"]))
		self.assertGreaterEqual(frappe.db.count("Loan Repayment Schedule", {"loan": loan}), 2)
		self.check(due)

	def test_repeated_calculation_is_stable(self):
		emi = instalment()
		fx.loan(self.person, first_due="2026-06-10")
		for _ in range(3):
			slip = self.check(emi + penalty(emi, 5))
			with extensions.service():
				slip.discard()
			frappe.db.commit()

	def test_penalty_already_booked_for_a_future_day_is_refused_with_a_reason(self):
		loan = fx.loan(self.person, first_due="2026-06-10")
		with fx.today_is("2026-06-25"):
			fx.post_loan(loan)
		other = fx.employee("Other")
		r = self.generate()
		self.assertEqual([x["employee"] for x in r["rows"]], [other])
		self.assertIn("days that have not passed", r["failed"][0]["error"])

	def test_every_role_that_prepares_gets_the_same_amount(self):
		emi = instalment()
		fx.loan(self.person, first_due="2026-06-10")
		for user in ("hr_user", "payroll", "hr", "system"):
			with self.subTest(user), as_user(user):
				slip = self.check(emi + penalty(emi, 5))
			with extensions.service():
				slip.discard()
			frappe.db.commit()

	def repay(self, loan, amount):
		doc = frappe.get_doc({"doctype": "Loan Repayment", "against_loan": loan, "company": COMPANY, "applicant_type": "Employee",
			"applicant": self.person, "posting_date": TODAY, "value_date": TODAY, "amount_paid": amount, "repayment_type": "Normal Repayment"}).insert()
		doc.submit()
		frappe.db.commit()


class TestLoanAmountsWithoutLoanAccounting(TestLoanAmounts):
	accounting = 0
