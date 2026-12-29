"""Payroll Phase 1 against a real site with real HRMS and Lending documents.

Destructive. Runs only on a site whose site_config has "st_payroll_disposable_site": 1:

    bench --site <disposable site> run-tests --module st_automation.tests.test_payroll_integration
"""
import subprocess
import sys
from unittest import mock

import frappe
from frappe.utils import add_days, flt, getdate, nowdate

from st_automation.api import payroll as api
from st_automation.payroll import access, drafts, extensions, lock
from st_automation.tests import payroll_fixtures as fx
from st_automation.tests.payroll_fixtures import COMPANY, OTHER, PayrollCase, as_user

setUpModule = fx.set_up_module


class TestGeneration(PayrollCase):
	def test_four_eligible_employees_give_exactly_four_drafts(self):
		people = [fx.employee(f"P{i}") for i in range(4)]
		fx.employee("No Structure", base=None)
		p = self.preview()
		self.assertEqual((len(p["eligible"]), len(p["excluded"]), p["pending_count"]), (4, 1, 4))
		self.assertEqual(p["payroll"]["status"], "ready")
		r = self.generate()
		self.assertEqual(sorted(x["employee"] for x in r["rows"]), sorted(people))
		self.assertEqual({x["status"] for x in r["rows"]}, {"Draft"})
		self.assertEqual((r["created"], r["draft_count"], r["submitted_count"], r["pending_count"]), (4, 4, 0, 0))
		self.assertEqual(r["status"], "drafts_generated")
		entry = frappe.get_doc("Payroll Entry", r["payroll_entry"])
		self.assertEqual((entry.docstatus, entry.status, entry.st_managed, entry.st_run_type, entry.number_of_employees), (1, "Submitted", 1, "Main", 4))
		self.assertEqual(flt(r["total_net_payout"]), 4 * 49500)

	def test_repeated_request_creates_nothing(self):
		fx.employee("P1")
		p = self.preview()
		self.generate()
		stale = api.run_payroll_and_report(COMPANY, *self.period, eligibility_snapshot=p["snapshot"], acknowledged_excluded=[])
		self.assertEqual(stale["status"], "error")
		self.assertIn("changed", stale["message"])
		again = self.generate()
		self.assertEqual((again["created"], again["total_processed"]), (0, 1))
		self.assertEqual(frappe.db.count("Payroll Entry", {"company": COMPANY}), 1)

	def test_draft_equals_the_slip_hrms_makes(self):
		start, end = self.period
		cases = {
			"plain": fx.employee("Plain"),
			"joiner": fx.employee("Joiner", date_of_joining=add_days(start, 9)),
			"leaver": fx.employee("Leaver"),
			"extras": fx.employee("Extras"),
		}
		frappe.db.set_value("Employee", cases["leaver"], {"status": "Left", "relieving_date": add_days(start, 14)})
		for component, amount in (("STPT Bonus", 7000), ("STPT Fine", 450)):
			a = frappe.get_doc({"doctype": "Additional Salary", "employee": cases["extras"], "company": COMPANY, "salary_component": component,
				"amount": amount, "payroll_date": end, "currency": "INR", "overwrite_salary_structure_amount": 0}).insert()
			a.submit()
		frappe.db.commit()
		native = {}
		for name, employee in cases.items():
			frappe.db.savepoint("native")
			native[name] = self._comparable(frappe.get_doc("Salary Slip", self.native_slip(employee, deduct_tax_for_unsubmitted_tax_exemption_proof=1).insert().name))
			frappe.db.rollback(save_point="native")
		frappe.db.rollback()
		self.generate()
		for name, employee in cases.items():
			ours = self._comparable(frappe.get_doc("Salary Slip", {"employee": employee, "docstatus": 0}))
			self.assertEqual(ours, native[name], name)
		self.assertLess(native["joiner"]["net_pay"], native["plain"]["net_pay"])
		self.assertLess(native["leaver"]["net_pay"], native["plain"]["net_pay"])
		self.assertEqual(native["extras"]["gross_pay"], 57000)

	def test_result_does_not_depend_on_who_prepares_it(self):
		a = fx.employee("A")
		old = self.native_slip(a, fx.month(-1)).insert()
		old.submit()
		frappe.db.commit()
		native = self.native_slip(a).insert()
		expected = (native.year_to_date, native.gross_year_to_date, native.month_to_date, native.net_pay)
		self.assertEqual(expected[0], 99000)
		for user in ("hr", "payroll", "system", "hr_user"):
			frappe.db.rollback()
			fx_slips = frappe.get_all("Salary Slip", {"company": COMPANY, "docstatus": 0}, pluck="name")
			for name in fx_slips:
				with extensions.service():
					frappe.get_doc("Salary Slip", name).discard()
			frappe.db.commit()
			with as_user(user), self.subTest(user):
				r = self.generate()
				self.assertEqual(r["failed"], [])
				s = frappe.get_doc("Salary Slip", next(x["salary_slip"] for x in r["rows"] if x["employee"] == a))
				self.assertEqual((s.year_to_date, s.gross_year_to_date, s.month_to_date, s.net_pay), expected)

	def test_loan_deduction_does_not_depend_on_the_default_company_of_the_user(self):
		a = fx.employee("A")
		fx.loan(a)
		seen = {}
		self.addCleanup(frappe.defaults.clear_user_default, "company", "stpt_hr@example.com")
		for company in (COMPANY, OTHER):
			frappe.defaults.set_user_default("company", company, "stpt_hr@example.com")
			frappe.clear_cache(user="stpt_hr@example.com")
			with as_user("hr"), extensions.service():
				calculated, failed = drafts.calculate({
					"company": COMPANY, "start_date": self.period[0], "end_date": self.period[1],
					"cost_center": None, "st_run_type": "Main", "st_original_entry": None,
				}, [a])
			self.assertEqual(failed, [])
			seen[company] = calculated[a]["st_projected_loan"]
		self.assertGreater(seen[COMPANY], 0)
		self.assertEqual(seen[COMPANY], seen[OTHER])

	maxDiff = None

	def _comparable(self, doc):
		skip = {"name", "parent", "owner", "creation", "modified", "modified_by", "payroll_entry", "idx"}
		clean = lambda d: {k: v for k, v in d.items() if k not in skip}  # noqa: E731
		out = clean(doc.as_dict())
		return {k: [clean(r) for r in v] if isinstance(v, list) else v for k, v in out.items()}

	def test_one_failing_employee_does_not_stop_or_pollute_the_run(self):
		good, bad = fx.employee("Good"), fx.employee("Bad")
		real = drafts._new_slip

		def broken(entry, employee):
			if employee == bad:
				frappe.throw("Broken <b>attendance</b>")
			return real(entry, employee)

		with mock.patch.object(drafts, "_new_slip", broken):
			r = self.generate()
		self.assertEqual([x["employee"] for x in r["rows"]], [good])
		self.assertEqual([(f["employee"], f["error"]) for f in r["failed"]], [(bad, "Broken attendance")])
		entry = frappe.get_doc("Payroll Entry", r["payroll_entry"])
		self.assertEqual([e.employee for e in entry.employees], [good])
		self.assertEqual(r["pending_count"], 1)

	def test_fault_while_saving_leaves_nothing_behind(self):
		people = [fx.employee(f"P{i}") for i in range(3)]
		fx.loan(people[0])
		before, calls = fx.fingerprint(), []

		def broken(slip):
			if slip.flags.ignore_validate:  # the final insert, not the calculation
				calls.append(slip.employee)
			if len(calls) == 2:
				raise RuntimeError("fault")

		with mock.patch("hrms.payroll.doctype.salary_slip.salary_slip.SalarySlip.on_update", broken, create=True):
			self.assertIn("fault", self.generate(ok=False))
		self.assertEqual(frappe.db.count("Payroll Entry", {"company": COMPANY}) + frappe.db.count("Salary Slip", {"company": COMPANY}), 0)
		self.assertEqual(before, fx.fingerprint())
		self.assertFalse(lock.is_locked(COMPANY))
		self.assertFalse(extensions.in_service() or frappe.flags.st_loan_scope)
		self.assertEqual(self.generate()["created"], 3)

	def test_excluded_employees_must_be_acknowledged(self):
		fx.employee("P1")
		fx.employee("No Structure", base=None)
		self.assertIn("acknowledged", self.generate(ok=False, acknowledged_excluded=[]))
		self.assertEqual(frappe.db.count("Salary Slip", {"company": COMPANY}), 0)

	def test_missing_payable_account_is_reported_not_created(self):
		fx.employee("P1")
		account = frappe.db.get_value("Company", COMPANY, "default_payroll_payable_account")
		frappe.db.set_value("Company", COMPANY, "default_payroll_payable_account", None)
		frappe.db.commit()
		try:
			self.assertIn("Default Payroll Payable Account", self.generate(ok=False))
			self.assertFalse(frappe.db.get_value("Company", COMPANY, "default_payroll_payable_account"))
		finally:
			frappe.db.set_value("Company", COMPANY, "default_payroll_payable_account", account)
			frappe.db.commit()

	def test_sixty_employees(self):
		for i in range(60):
			fx.employee(f"Many{i}")
		frappe.db.commit()
		r = self.generate()
		self.assertEqual((r["created"], r["total_processed"], len({x["employee"] for x in r["rows"]})), (60, 60, 60))


class TestFuturePeriods(PayrollCase):
	def test_next_month_can_be_drafted_but_not_later_months(self):
		fx.employee("P1")
		frappe.db.commit()
		self.assertEqual(self.generate(fx.month(1))["created"], 1)
		for refused in (api.get_payroll_eligibility(COMPANY, *fx.month(2)), api.run_payroll_and_report(COMPANY, *fx.month(2))):
			self.assertEqual(refused["status"], "error")
			self.assertIn("next month only", refused["message"])
		self.assertEqual(frappe.db.count("Payroll Entry", {"company": COMPANY}), 1)

	def test_submission_of_a_future_month_names_the_date(self):
		fx.employee("P1")
		r = self.generate(fx.month(1))
		self.assertFalse(r["submission"]["allowed"])
		self.assertIn("has not started", r["submission"]["reason"])
		self.assertIn("has not started", api.submit_payroll(r["payroll_entry"], "x", 1)["message"])

	def test_only_test_mode_submits_a_later_month(self):
		"""With a loan: its instalments up to that month are raised, deducted and booked."""
		who = fx.employee("P1")
		name = fx.loan(who, first_due=fx.month(2)[1])
		self.period = fx.month(3)
		self.assertEqual(api.get_payroll_eligibility(COMPANY, *self.period)["status"], "error")
		with mock.patch.dict(frappe.local.conf, {"st_payroll_test_mode": 1}):
			r = self.generate()
			self.assertTrue(r["submission"]["allowed"], r["submission"]["reason"])
			seen = api.get_payroll_confirmation(r["payroll_entry"])["data"]
			answer = api.submit_payroll(r["payroll_entry"], seen["snapshot"], 1)
			self.assertEqual(answer["status"], "success", answer["message"])
			state = self.preview()["payroll"]
		self.assertEqual(state["status"], "payroll_completed")
		self.assertGreater(state["rows"][0]["loan_repayment"], 0)
		self.assertEqual(frappe.db.count("Loan Repayment", {"against_loan": name, "docstatus": 1}), 1)


class TestLoans(PayrollCase):
	def test_drafting_next_month_changes_no_loan_or_ledger_row(self):
		for i in range(2):
			fx.loan(fx.employee(f"Borrower{i}"))
		before = fx.fingerprint()
		self.assertTrue(before["Loan Demand"][0] and before["GL Entry"][0])
		r = self.generate(fx.month(1))
		self.assertEqual(before, fx.fingerprint())
		self.assertEqual(frappe.db.count("Loan Repayment", {"company": COMPANY}), 0)
		self.assertTrue(all(x["loan_repayment"] > 0 for x in r["rows"]))

	def test_projection_is_what_lending_would_deduct(self):
		"""Same as native HRMS while nothing is overdue. (What differs afterwards: test_payroll_loans.)"""
		borrower, period = fx.employee("Borrower"), self.period
		fx.loan(borrower, first_due=period[1])
		row = self.generate(period)["rows"][0]
		self.assertGreater(row["loan_repayment"], 0)
		slip = frappe.get_doc("Salary Slip", row["salary_slip"])
		stored = (slip.total_loan_repayment, slip.net_pay)
		self.assertEqual(stored, (row["loan_repayment"], row["net_pay"]))
		with extensions.service():
			slip.discard()
		native = self.native_slip(borrower, period).insert()
		native.set("loans", [])
		native.save()
		self.assertEqual((native.total_loan_repayment, native.net_pay), stored)

	def test_drafting_again_gives_the_same_deduction(self):
		fx.loan(fx.employee("Borrower"))
		period, seen = fx.month(1), []
		for _ in range(3):
			row = self.generate(period)["rows"][0]
			seen.append((row["net_pay"], row["loan_repayment"]))
			with extensions.service():
				frappe.get_doc("Salary Slip", row["salary_slip"]).discard()
			frappe.db.commit()
		self.assertEqual(len(set(seen)), 1, seen)
		self.assertEqual(len(self.preview(period)["payroll"]["cancelled"]), 3)

	def test_large_loan_is_held_and_left_out_of_totals(self):
		fx.loan(fx.employee("Deep", base=20000), amount=500000, periods=6)
		fx.employee("Fine")
		r = self.generate()
		held = [x for x in r["rows"] if x["held"]]
		self.assertEqual(len(held), 1)
		self.assertIn("exceeds earnings", held[0]["issue"])
		self.assertLess(held[0]["net_pay"], 0)
		self.assertEqual((r["held_count"], r["total_net_payout"]), (1, 49500))

	def test_hr_user_can_draft_and_gains_nothing_else(self):
		mine, other = fx.employee("Borrower"), fx.employee("Second")
		loan, other_loan = fx.loan(mine), fx.loan(other)
		before = fx.fingerprint()
		with as_user("hr_user"):
			r = self.generate(fx.month(1))
			self.assertEqual((r["created"], r["failed"]), (2, []))
			demand = {"doctype": "Process Loan Demand", "loan": loan, "posting_date": nowdate()}
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc(demand).insert()
			with extensions.loan_scope([loan]):
				self.assertTrue(frappe.get_doc(demand).has_permission("submit"))
				self.assertFalse(frappe.get_doc(demand).has_permission("cancel"))
				self.assertFalse(frappe.get_doc({**demand, "loan": other_loan}).has_permission("submit"))
			self.assertFalse(frappe.get_doc(demand).has_permission("submit"))
			self.assertFalse(frappe.has_permission("Loan", "write"))
		self.assertEqual(before, fx.fingerprint())
		self.assertEqual({s.owner for s in frappe.get_all("Salary Slip", {"company": COMPANY}, ["owner"])}, {"stpt_hr_user@example.com"})

	def test_nothing_is_queued_for_undone_documents(self):
		fx.loan(fx.employee("Borrower"))
		p = self.preview(fx.month(1))
		seen = []
		real = frappe.db.savepoint
		with mock.patch("frappe.utils.background_jobs.enqueue", side_effect=lambda m, *a, **k: seen.append(m)), \
			mock.patch.object(frappe, "enqueue", side_effect=lambda m, *a, **k: seen.append(m)):
			with drafts.undone():
				frappe.db.after_commit.add(lambda: seen.append("ran"))
			api.run_payroll_and_report(COMPANY, *fx.month(1), eligibility_snapshot=p["snapshot"], acknowledged_excluded=[])
		self.assertEqual([m for m in seen if "loan" in str(m).lower() or m == "ran"], [])


class TestEligibility(PayrollCase):
	def test_same_people_as_hrms(self):
		from hrms.payroll.doctype.payroll_entry.payroll_entry import get_employee_list

		start, end = self.period
		fx.employee("Plain")
		fx.employee("Joiner", date_of_joining=add_days(start, 5))
		left = fx.employee("Leaver")
		gone = fx.employee("Gone")
		frappe.db.set_value("Employee", left, {"status": "Left", "relieving_date": add_days(start, 10)})
		frappe.db.set_value("Employee", gone, {"status": "Left", "relieving_date": add_days(start, -1)})
		frappe.db.set_value("Employee", fx.employee("Inactive"), "status", "Inactive")
		fx.employee("Later", date_of_joining=add_days(end, 3))
		fx.employee("No Structure", base=None)
		fx.employee("Elsewhere", company=OTHER)
		frappe.db.commit()
		p = self.preview()
		native = get_employee_list(frappe._dict(company=COMPANY, currency="INR", start_date=start, end_date=end, payroll_frequency="Monthly",
			salary_slip_based_on_timesheet=0, payroll_payable_account=frappe.db.get_value("Company", COMPANY, "default_payroll_payable_account")), ignore_match_conditions=True)
		self.assertEqual(sorted(e["name"] for e in p["eligible"]), sorted(e.employee for e in native))
		self.assertEqual(len(p["eligible"]), 3)
		self.assertEqual({e["employee_name"]: e["reason"].split(" ")[0] for e in p["not_applicable"]}, {"Inactive": "Employee", "Later": "Joins"})
		self.assertEqual([e["employee_name"] for e in p["excluded"]], ["No Structure"])

	def test_what_hrms_drops_silently_is_shown_with_a_reason(self):
		fx.employee("P1")
		frappe.db.set_value("Salary Structure Assignment", {"company": COMPANY}, "payroll_payable_account", "Debtors - STPT")
		self.assertIn("payable account", self.preview()["excluded"][0]["reason"])
		frappe.db.rollback()
		fx.reset()
		fx.employee("P2")
		frappe.db.set_value("Salary Structure", fx.STRUCTURE, "is_active", "No")
		self.assertIn("not active", self.preview()["excluded"][0]["reason"])

	def test_each_employee_shows_the_slip_they_already_have(self):
		a, b = fx.employee("A"), fx.employee("B")
		self.native_slip(a).insert().submit()
		self.native_slip(b).insert()
		fx.employee("C")
		frappe.db.commit()
		p = self.preview()
		self.assertEqual([e["state"] for e in p["eligible"]], ["Submitted", "Draft", "Ready"])
		self.assertEqual(p["pending_count"], 1)

	def test_a_new_slip_makes_the_preview_stale(self):
		a = fx.employee("A")
		old = self.preview()["snapshot"]
		self.native_slip(a).insert()
		self.assertNotEqual(old, self.preview()["snapshot"])


class TestReconciliation(PayrollCase):
	def test_submitted_slip_in_a_draft_entry_is_not_called_draft(self):
		entry, slips = self.legacy_entry([fx.employee("A"), fx.employee("B")])
		slips[0].submit()
		frappe.db.commit()
		s = self.preview()["payroll"]
		self.assertEqual([r["status"] for r in s["rows"]], ["Submitted", "Draft"])
		self.assertIn("Payroll entry is not submitted", s["rows"][0]["issue"])
		self.assertIn("accrual is missing", s["rows"][0]["issue"])
		self.assertEqual((s["status"], s["draft_count"], s["submitted_count"]), ("requires_attention", 1, 1))
		self.assertEqual((s["runs"][0]["name"], s["runs"][0]["run_type"], s["runs"][0]["document_status"]), (entry.name, "Legacy", "Draft"))

	def test_submitted_entry_alone_does_not_mean_completed(self):
		entry, slips = self.legacy_entry([fx.employee("A")])
		slips[0].submit()
		frappe.db.set_value("Payroll Entry", entry.name, {"docstatus": 1, "status": "Submitted"})  # what the former code did
		s = self.preview()["payroll"]
		self.assertEqual(s["status"], "requires_attention")
		self.assertEqual(s["rows"][0]["issue"], "Salary accrual is missing from accounting")

	def test_completed_then_paid_native_payroll(self):
		people = [fx.employee("A"), fx.employee("B")]
		entry, slips = self.legacy_entry(people)
		for s in slips:
			s.submit()
		frappe.db.set_value("Payroll Entry", entry.name, {"docstatus": 1, "status": "Submitted"})
		entry.reload()
		entry.payment_account = frappe.db.get_value("Account", {"account_name": "STPT Bank", "company": COMPANY})
		entry.make_accrual_jv_entry([frappe.get_doc("Salary Slip", s.name) for s in slips])
		state = self.preview()
		self.assertEqual((state["payroll"]["status"], state["payroll"]["submission"]["allowed"]), ("payroll_completed", False))
		dash = api.get_payroll_dashboard_summary(COMPANY, getdate(self.period[0]).month, getdate(self.period[0]).year)["data"]
		self.assertTrue(dash["is_fully_processed"])
		frappe.get_doc("Journal Entry", entry.make_bank_entry().name).update({"cheque_no": "T", "cheque_date": nowdate()}).submit()
		self.assertEqual(self.preview()["payroll"]["status"], "payment_completed")

	def test_loan_deduction_without_repayment_is_flagged(self):
		borrower = fx.employee("Borrower")
		fx.loan(borrower)
		entry, slips = self.legacy_entry([borrower])
		slips[0].submit()
		self.assertNotIn("no loan repayment", self.preview()["payroll"]["rows"][0]["issue"])
		frappe.db.set_value("Salary Slip Loan", {"parent": slips[0].name}, "loan_repayment_entry", None)
		self.assertIn("Loan deduction has no loan repayment", self.preview()["payroll"]["rows"][0]["issue"])

	def test_orphan_draft_is_reported_and_never_adopted(self):
		orphan = self.native_slip(fx.employee("Orphan")).insert()
		fx.employee("New")
		r = self.generate()
		self.assertEqual((r["created"], r["run_type"]), (1, "Supplementary"))
		self.assertFalse(frappe.db.get_value("Salary Slip", orphan.name, "payroll_entry"))
		self.assertEqual(r["status"], "requires_attention")
		self.assertIn("Not linked", next(x["issue"] for x in r["rows"] if x["salary_slip"] == orphan.name))

	def test_existing_legacy_drafts_are_shown_not_replaced(self):
		entry, slips = self.legacy_entry([fx.employee("A"), fx.employee("B")])
		r = self.generate()
		self.assertEqual((r["created"], r["draft_count"], r["status"]), (0, 2, "drafts_generated"))
		self.assertEqual({x["salary_slip"] for x in r["rows"]}, {s.name for s in slips})

	def test_nothing_is_prepared_beside_a_payroll_made_elsewhere(self):
		"""Such a supplementary draft could never be submitted."""
		a, b = fx.employee("A"), fx.employee("B")
		kept = self.generate()["payroll_entry"]
		api.exclude_employees(COMPANY, *self.period, frappe.as_json([a]), "Payment on hold", snapshot=self.preview()["snapshot"])
		entry, slips = self.legacy_entry([fx.employee("C")])
		new = fx.employee("New")
		self.assertEqual(self.preview()["payroll"]["main_blocked"], entry.name)
		self.assertIn("Complete or cancel that payroll in Desk", self.generate(ok=False))
		again = lambda: api.reinclude_employee(COMPANY, *self.period, a, self.preview()["snapshot"])  # noqa: E731
		self.assertIn("Complete or cancel that payroll in Desk", again()["message"])
		self.assertFalse(frappe.db.exists("Salary Slip", {"employee": ["in", [a, new]], "docstatus": 0}))

		frappe.delete_doc("Salary Slip", slips[0].name)
		frappe.db.commit()
		self.assertIsNone(self.preview()["payroll"]["main_blocked"])
		self.assertEqual(again()["status"], "success")
		self.assertEqual({frappe.db.get_value("Salary Slip", {"employee": e, "docstatus": 0}, "payroll_entry") for e in (a, b)}, {kept})

	def test_old_drafts_are_discarded_and_kept_as_records(self):
		a, b = fx.employee("A"), fx.employee("B")
		entry, slips = self.legacy_entry([a, b])
		half = frappe.copy_doc(entry)  # a second old run that is still a draft document
		half.docstatus, half.employees = 0, []
		half.insert(ignore_permissions=True)
		extra = frappe.copy_doc(slips[0])
		extra.payroll_entry, extra.flags.ignore_validate = half.name, True
		extra.insert(ignore_permissions=True)
		frappe.db.commit()
		ledger = frappe.db.count("GL Entry")
		discard = lambda s: api.discard_old_payroll(COMPANY, *self.period, s)  # noqa: E731

		before = self.preview()
		self.assertEqual(set(before["payroll"]["old_payroll"]["runs"]), {entry.name, half.name})
		self.assertEqual(discard("stale")["status"], "error")
		answer = discard(before["snapshot"])
		self.assertEqual(answer["status"], "success", answer["message"])

		state = answer["data"]["payroll"]
		self.assertEqual((state["main_blocked"], state["old_payroll"], state["total_processed"]), (None, None, 0))
		self.assertEqual({frappe.db.get_value("Salary Slip", s.name, "docstatus") for s in [*slips, extra]}, {2})
		self.assertEqual({frappe.db.get_value("Payroll Entry", e, "docstatus") for e in (entry.name, half.name)}, {2})
		self.assertEqual(frappe.db.count("GL Entry"), ledger)
		self.assertEqual(self.generate()["draft_count"], 2)
		self.assertIn("no old payroll", discard(self.preview()["snapshot"])["message"])  # never the managed run

	def discard_old(self, ok=True):
		r = api.discard_old_payroll(COMPANY, *self.period, self.preview()["snapshot"])
		self.assertEqual(r["status"], "success" if ok else "error", r["message"])
		return r["data"]["payroll"] if ok else r["message"]

	def test_old_submitted_slips_give_their_loan_repayment_back(self):
		"""What the former code left: submitted slips, booked repayments, no salary accounting."""
		who = fx.employee("A")
		self.period = fx.month(-1)
		loan = fx.loan(who, first_due=self.period[1])
		_entry, slips = self.legacy_entry([who, fx.employee("B")])
		slips[0].submit()
		loose = self.native_slip(fx.employee("Loose")).insert()  # belongs to no run at all
		loose.submit()
		frappe.db.commit()
		repayment = frappe.db.get_value("Salary Slip Loan", {"parent": slips[0].name}, "loan_repayment_entry")
		self.assertEqual(frappe.db.get_value("Loan Repayment", repayment, "docstatus"), 1)
		paid = frappe.db.get_value("Loan", loan, "total_principal_paid")
		self.assertGreater(paid, 0)
		self.assertEqual(self.preview()["payroll"]["old_payroll"]["submitted"], 2)

		with as_user("payroll"):
			self.assertRaises(frappe.PermissionError, api.discard_old_payroll, COMPANY, *self.period, self.preview()["snapshot"])
		with as_user("hr"):
			state = self.discard_old()
		self.assertEqual((state["total_processed"], state["old_payroll"]), (0, None))
		self.assertEqual(frappe.db.get_value("Loan Repayment", repayment, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value("Loan", loan, "total_principal_paid"), 0)
		self.assertFalse(frappe.db.count("GL Entry", {"voucher_no": repayment, "is_cancelled": 0}))

		r = self.generate()
		self.assertEqual((r["draft_count"], r["failed"]), (3, []))
		self.assertGreater(next(x for x in r["rows"] if x["employee"] == who)["loan_repayment"], 0)  # due again
		seen = api.get_payroll_confirmation(r["payroll_entry"])["data"]
		answer = api.submit_payroll(r["payroll_entry"], seen["snapshot"], 1)
		self.assertEqual(answer["status"], "success", answer["message"])
		self.assertEqual(self.preview()["payroll"]["status"], "payroll_completed")

	def submit_run(self, entry):
		seen = api.get_payroll_confirmation(entry)
		self.assertEqual(seen["status"], "success", seen.get("message"))
		answer = api.submit_payroll(entry, seen["data"]["snapshot"], 1)
		self.assertEqual(answer["status"], "success", answer["message"])

	def test_supplementary_runs_survive_the_discarded_main_payroll(self):
		"""An old payroll with one loose slip, a submitted and a draft supplementary payroll beside it."""
		self.period = fx.month(-1)
		loose = self.native_slip(fx.employee("Old")).insert()
		loose.submit()
		fx.employee("Second")
		frappe.db.commit()
		first = self.generate()
		self.submit_run(first["payroll_entry"])
		fx.employee("Third")
		frappe.db.commit()
		draft = self.generate()["payroll_entry"]

		state = self.discard_old()
		self.assertEqual((state["old_payroll"], state["main_blocked"], state["submitted_count"], state["draft_count"]), (None, None, 1, 1))
		new = self.generate()["payroll_entry"]
		for entry in dict.fromkeys((new, draft)):
			self.submit_run(entry)
		state = self.preview()["payroll"]
		self.assertEqual((state["status"], state["submitted_count"]), ("payroll_completed", 3))

	def test_supplementary_run_linked_to_the_old_payroll_does_not_block(self):
		"""As the first release left it: a draft supplementary payroll that names the old run as its original."""
		self.period = fx.month(-1)
		extra = fx.employee("Extra")
		frappe.db.commit()
		draft = self.generate()["payroll_entry"]
		entry, slips = self.legacy_entry([fx.employee("A"), fx.employee("B")])
		for slip in slips:
			slip.submit()
		frappe.db.set_value("Payroll Entry", entry.name, {"docstatus": 1, "status": "Submitted"})
		frappe.db.set_value("Payroll Entry", draft, {"st_run_type": "Supplementary", "st_original_entry": entry.name})
		frappe.db.commit()

		state = self.discard_old()
		self.assertEqual((state["old_payroll"], state["submitted_count"], state["draft_count"]), (None, 0, 1))
		self.assertEqual(frappe.db.get_value("Payroll Entry", entry.name, "docstatus"), 2)
		main = self.generate()["payroll_entry"]
		for name in (main, draft):
			self.submit_run(name)
		self.assertEqual(frappe.db.get_value("Salary Slip", {"employee": extra, "docstatus": 1}, "payroll_entry"), draft)
		self.assertEqual(self.preview()["payroll"]["status"], "payroll_completed")

	def test_old_payroll_with_a_later_repayment_is_kept(self):
		who = fx.employee("A")
		fx.loan(who, first_due=fx.month(-1)[1])
		self.period = fx.month(-1)
		_entry, slips = self.legacy_entry([who])
		slips[0].submit()
		later = self.native_slip(who, fx.month(0)).insert()
		later.submit()
		frappe.db.commit()
		self.assertIn("later repayment", self.discard_old(ok=False))
		self.assertEqual(frappe.db.get_value("Salary Slip", slips[0].name, "docstatus"), 1)

	def test_booked_old_payroll_is_kept(self):
		people = [fx.employee("A"), fx.employee("B")]
		entry, slips = self.legacy_entry(people)
		slips[0].submit()
		frappe.db.set_value("Payroll Entry", entry.name, {"docstatus": 1, "status": "Submitted"})
		entry.reload()
		entry.make_accrual_jv_entry([frappe.get_doc("Salary Slip", slips[0].name)])
		frappe.db.commit()
		self.assertIsNone(self.preview()["payroll"]["old_payroll"])
		self.assertIn("no old payroll", self.discard_old(ok=False))
		self.assertEqual([frappe.db.get_value("Salary Slip", s.name, "docstatus") for s in slips], [1, 0])

	def test_drafts_of_every_run_stay_visible(self):
		fx.employee("A")
		first = self.generate()["payroll_entry"]
		fx.employee("B")
		second = self.generate()["payroll_entry"]
		fx.employee("C")
		r = self.generate()
		self.assertEqual([x["run_type"] for x in r["runs"]], ["Main", "Supplementary", "Supplementary"])
		self.assertEqual({x["payroll_entry"] for x in r["rows"]}, {first, second, r["payroll_entry"]})
		self.assertEqual(frappe.db.get_value("Payroll Entry", r["payroll_entry"], "st_original_entry"), first)

	def test_other_company_and_period_never_mix(self):
		fx.employee("A")
		fx.employee("Elsewhere", company=OTHER)
		self.generate(company=OTHER)
		self.generate(fx.month(-1))
		s = self.preview()
		self.assertEqual((s["payroll"]["rows"], s["payroll"]["status"], s["pending_count"]), ([], "ready", 1))
		d = api.get_payroll_dashboard_summary(COMPANY, getdate(self.period[0]).month, getdate(self.period[0]).year)["data"]
		self.assertEqual((d["processed_slips_count"], d["payroll_status"], d["is_fully_processed"]), (0, "ready", False))


class TestAccess(PayrollCase):
	def test_role_matrix(self):
		fx.employee("A")
		frappe.db.commit()
		can = {k: {a for a in access.ROLES if access.can(a, f"stpt_{k}@example.com")} for k in fx.ROLE_USERS}
		everything = set(access.ROLES)
		self.assertEqual(can, {
			"hr_user": {"view", "prepare"}, "payroll": everything - {"submit", "view_accounting"}, "hr": everything, "system": everything,
			"accounts": {"view", "view_loans", "view_exclusions", "view_accounting"}, "nobody": set(),
		})
		with as_user("accounts"):
			snapshot = self.preview()["snapshot"]
			with self.assertRaises(frappe.PermissionError):
				api.run_payroll_and_report(COMPANY, *self.period, eligibility_snapshot=snapshot)
		with as_user("nobody"):
			for call in (api.get_payroll_eligibility, api.run_payroll_and_report):
				with self.assertRaises(frappe.PermissionError):
					call(COMPANY, *self.period)

	def test_supplementary_run_needs_payroll_manager(self):
		fx.employee("A")
		with as_user("hr_user"):
			self.assertEqual(self.generate()["created"], 1)
		fx.employee("B")
		frappe.db.commit()
		with as_user("hr_user"), self.assertRaises(frappe.PermissionError):
			self.generate()
		self.assertEqual(frappe.db.count("Payroll Entry", {"company": COMPANY}), 1)
		with as_user("payroll"):
			self.assertEqual(self.generate()["run_type"], "Supplementary")

	def test_company_user_permission_is_enforced(self):
		a = fx.employee("A")
		fx.employee("Elsewhere", company=OTHER)
		self.generate()
		slip = frappe.db.get_value("Salary Slip", {"employee": a})
		frappe.get_doc({"doctype": "User Permission", "user": "stpt_hr@example.com", "allow": "Company", "for_value": OTHER}).insert()
		frappe.db.commit()
		start, end = self.period
		with as_user("hr"):
			blocked = (
				lambda: api.get_payroll_eligibility(COMPANY, start, end),
				lambda: api.run_payroll_and_report(COMPANY, start, end),
				lambda: api.get_payroll_dashboard_summary(COMPANY, 1, 2026),
				lambda: api.get_salary_slips_summary(COMPANY),
				lambda: api.get_active_loans(COMPANY),
				lambda: api.get_active_employees(COMPANY),
				lambda: api.quick_add_incentive(a, 100),
				lambda: api.assign_salary_structure(a, fx.STRUCTURE, start, OTHER, 1),
				lambda: api.submit_payroll(frappe.db.get_value("Salary Slip", slip, "payroll_entry")),
			)
			for i, call in enumerate(blocked):
				with self.subTest(i), self.assertRaises(frappe.PermissionError):
					call()
			self.assertEqual(api.get_salary_slip_print_html(slip)["status"], "error")
			self.assertEqual(api.get_salary_slips_summary()["data"]["count"], 0)
			self.assertEqual({s["company"] for s in api.get_salary_structures()["data"]}, {OTHER})
			self.assertEqual(self.generate(company=OTHER)["created"], 1)


class TestGuards(PayrollCase):
	def setUp(self):
		super().setUp()
		self.employee = fx.employee("A")
		r = self.generate()
		self.entry, self.slip = r["payroll_entry"], r["rows"][0]["salary_slip"]

	def refused(self, call, *errors):
		with self.assertRaises(errors or frappe.ValidationError):
			call()
		frappe.db.rollback()

	def test_managed_documents_change_only_through_the_service(self):
		from frappe.client import set_value

		get = frappe.get_doc
		for user in ("Administrator", "stpt_hr@example.com"):
			frappe.set_user(user)
			for name, call in {
				"submit": lambda: get("Salary Slip", self.slip).submit(),
				"submit ignoring permissions": lambda: get("Salary Slip", self.slip).update({"flags": 0}).submit(),
				"discard": lambda: get("Salary Slip", self.slip).discard(),
				"delete": lambda: frappe.delete_doc("Salary Slip", self.slip, force=1, ignore_permissions=True),
				"edit": lambda: get("Salary Slip", self.slip).save(),
				"unlink": lambda: set_value("Salary Slip", self.slip, "payroll_entry", ""),
				"cancel entry": lambda: get("Payroll Entry", self.entry).cancel(),
				"delete entry": lambda: frappe.delete_doc("Payroll Entry", self.entry, force=1, ignore_permissions=True),
				"create slips": lambda: get("Payroll Entry", self.entry).create_salary_slips(),
				"submit slips": lambda: get("Payroll Entry", self.entry).submit_salary_slips(),
			}.items():
				with self.subTest(name, user=user):
					self.refused(call)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Salary Slip", self.slip, "docstatus"), 0)
		self.assertEqual(frappe.db.get_value("Payroll Entry", self.entry, "docstatus"), 1)

	def test_nobody_can_attach_a_slip_or_forge_the_marker(self):
		other = fx.employee("B")
		self.refused(lambda: self.native_slip(other, payroll_entry=self.entry).insert())
		orphan = self.native_slip(fx.employee("C")).insert()
		orphan.payroll_entry = self.entry
		self.refused(orphan.save)
		entry, _ = self.legacy_entry([fx.employee("D")])
		entry.st_managed = 1
		self.refused(entry.save)

	def test_other_slips_follow_the_role_matrix_in_desk(self):
		slip = self.native_slip(fx.employee("B")).insert()
		frappe.db.commit()
		with as_user("hr_user"):
			self.assertTrue(frappe.has_permission("Salary Slip", "submit"))  # native HRMS allows it
			for action in ("submit", "discard"):
				with self.subTest(action):
					self.refused(getattr(frappe.get_doc("Salary Slip", slip.name), action), frappe.PermissionError)
		with as_user("hr"):
			frappe.get_doc("Salary Slip", slip.name).submit()
		self.assertEqual(frappe.db.get_value("Salary Slip", slip.name, "docstatus"), 1)

	def test_unmanaged_payroll_entry_keeps_native_behaviour(self):
		b = fx.employee("B")
		entry = frappe.get_doc({"doctype": "Payroll Entry", "company": COMPANY, "start_date": self.period[0], "end_date": self.period[1],
			"posting_date": self.period[1], "payroll_frequency": "Monthly", "currency": "INR", "exchange_rate": 1,
			"cost_center": frappe.db.get_value("Company", COMPANY, "cost_center"),
			"payroll_payable_account": frappe.db.get_value("Company", COMPANY, "default_payroll_payable_account"), "employees": [{"employee": b}]}).insert()
		entry.submit()
		self.assertEqual(frappe.db.count("Salary Slip", {"payroll_entry": entry.name, "docstatus": 0}), 1)
		entry.reload()
		entry.cancel()
		self.assertEqual(frappe.db.get_value("Payroll Entry", entry.name, "docstatus"), 2)

	def test_official_submission_needs_a_confirmation_and_the_role(self):
		self.assertIn("Confirm that", api.submit_payroll(self.entry)["message"])
		self.assertIn("changed since you reviewed", api.submit_payroll(self.entry, "x", 1)["message"])
		for user in ("hr_user", "payroll", "accounts"):
			with as_user(user), self.assertRaises(frappe.PermissionError):
				api.submit_payroll(self.entry, "x", 1)
		self.assertEqual(frappe.db.get_value("Salary Slip", self.slip, "docstatus"), 0)


class TestLock(PayrollCase):
	SCRIPT = """
import sys, time, frappe
frappe.init({site!r}); frappe.connect(); frappe.set_user("Administrator")
from st_automation.payroll import lock
{body}
"""

	def process(self, body):
		return subprocess.Popen([sys.executable, "-c", self.SCRIPT.format(site=frappe.local.site, body=body)],
			stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

	def test_second_process_is_refused_even_after_a_commit_and_freed_by_a_crash(self):
		fx.employee("A")
		frappe.db.commit()
		holder = self.process(f"with lock.payroll_lock({COMPANY!r}):\n    frappe.db.commit(); print('held', flush=True); sys.stdin.readline()")
		try:
			self.assertEqual(holder.stdout.readline().strip(), "held")
			self.assertEqual(self.preview()["payroll"]["status"], "processing")
			self.assertIn("already being processed", self.generate(ok=False))
			self.assertNotEqual(self.preview(company=OTHER)["payroll"]["status"], "processing")
		finally:
			holder.kill()
			holder.communicate()
		self.assertEqual(self.generate()["created"], 1)

	def test_concurrent_generation_makes_one_payroll(self):
		people = [fx.employee(f"P{i}") for i in range(3)]
		frappe.db.commit()
		snapshot = self.preview()["snapshot"]
		body = f"""
from st_automation.api.payroll import run_payroll_and_report as run
sys.stdin.readline()
print(run({COMPANY!r}, *{self.period!r}, eligibility_snapshot={snapshot!r}, acknowledged_excluded=[])["status"])"""
		workers = [self.process(body) for _ in range(4)]
		results = []
		for w in workers:
			w.stdin.write("go\n")
			w.stdin.flush()
		for w in workers:
			out, err = w.communicate(timeout=60)
			results.append(out.strip().splitlines()[-1] if out.strip() else err[-400:])
		frappe.db.rollback()
		self.assertEqual(sorted(results), ["error", "error", "error", "success"])
		self.assertEqual(frappe.db.count("Payroll Entry", {"company": COMPANY}), 1)
		self.assertEqual(frappe.db.count("Salary Slip", {"company": COMPANY}), len(people))
