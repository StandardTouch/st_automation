"""Phase 2: excluding, re-including and recalculating employees of a payroll under review.

Destructive, see test_payroll_integration.
"""
import json
import subprocess
import sys
from unittest import mock

import frappe
from frappe.utils import flt, get_last_day, now_datetime

from st_automation.api import payroll as api
from st_automation.payroll import corrections, drafts, exclusions, extensions, jobs, lock
from st_automation.tests import payroll_fixtures as fx
from st_automation.tests.payroll_fixtures import COMPANY, OTHER, PayrollCase, as_user

setUpModule = fx.set_up_module

REASON = "Attendance correction pending"


class ExclusionCase(PayrollCase):
	def setUp(self):
		super().setUp()
		frappe.cache.delete_value(jobs._key(COMPANY))

	def exclude(self, *employees, reason=REASON, remarks=None, ok=True, snapshot=None, company=None):
		r = api.exclude_employees(company or COMPANY, *self.period, json.dumps(employees), reason, remarks, snapshot or self.preview(company=company)["snapshot"])
		return self.answer(r, ok)

	def reinclude(self, employee, ok=True, snapshot=None):
		return self.answer(api.reinclude_employee(COMPANY, *self.period, employee, snapshot or self.preview()["snapshot"]), ok)

	def recalculate(self, employee, ok=True, snapshot=None):
		return self.answer(api.recalculate_employee(COMPANY, *self.period, employee, snapshot or self.preview()["snapshot"]), ok)

	def answer(self, r, ok):
		self.assertEqual(r["status"], "success" if ok else "error", r["message"])
		frappe.db.rollback()  # what was answered must have been saved
		return r["data"] if ok else r["message"]

	def review(self):
		return self.preview()["review"]

	def categories(self):
		return {r["employee"]: r["category"] for r in self.review()["rows"]}

	def slip(self, employee, docstatus=0):
		return frappe.db.get_value("Salary Slip", {"employee": employee, "docstatus": docstatus, "start_date": self.period[0]})

	def records(self, employee, **filters):
		return frappe.get_all("Payroll Exclusion", {"employee": employee, **filters}, ["*"], order_by="creation, name")

	def check_totals(self):
		"""Compare every total with the salary slips themselves."""
		r = self.review()
		slips = frappe.get_all("Salary Slip", {"company": COMPANY, "docstatus": 0, "start_date": self.period[0], "net_pay": [">=", 0]},
			["gross_pay", "total_deduction", "total_loan_repayment", "net_pay"])
		self.assertEqual(r["counts"]["ready"], len(slips))
		for field, source in (("gross_pay", "gross_pay"), ("regular_deduction", "total_deduction"), ("loan_repayment", "total_loan_repayment"), ("net_pay", "net_pay")):
			self.assertAlmostEqual(r["payable"][field], sum(s[source] for s in slips), places=2)
		return r


class TestBeforeDrafts(ExclusionCase):
	def test_exclude_one_then_generate_the_others(self):
		a, b = fx.employee("A"), fx.employee("B")
		r = self.exclude(a)
		self.assertEqual((r["pending"], r["review"]["counts"]["selected"], r["review"]["counts"]["excluded"]), ([b], 1, 1))
		self.assertEqual(self.categories(), {a: "excluded", b: "not_prepared"})
		x = self.records(a)[0]
		self.assertEqual((x.stage, x.status, x.reason, x.excluded_by, x.payroll_entry, x.salary_slip), ("Before Drafts", "Excluded", REASON, "Administrator", None, None))
		out = self.generate()
		self.assertEqual([s["employee"] for s in out["rows"]], [b])
		self.assertEqual([e.employee for e in frappe.get_doc("Payroll Entry", out["payroll_entry"]).employees], [b])
		self.check_totals()

	def test_everybody_excluded_makes_no_payroll_entry(self):
		people = [fx.employee(n) for n in "AB"]
		self.assertEqual(self.exclude(*people)["pending"], [])
		self.assertIn("Every payable employee is excluded", self.generate(ok=False))
		self.assertEqual(frappe.db.count("Payroll Entry", {"company": COMPANY}), 0)

	def test_reinclude_before_drafts(self):
		a = fx.employee("A")
		self.exclude(a)
		self.assertEqual(self.reinclude(a)["pending"], [a])
		x = self.records(a)[0]
		self.assertEqual((x.status, x.reincluded_by, x.active_key, x.replacement_slip), ("Re-included", "Administrator", None, None))
		self.assertTrue(x.reincluded_on)
		self.assertEqual(self.generate()["created"], 1)

	def test_reason_and_remarks(self):
		a = fx.employee("A")
		frappe.db.commit()  # a refused request rolls back
		for reason, remarks, text in ((None, None, "Choose a reason"), ("", "x", "Choose a reason"), ("Because", None, "Choose a reason"),
				("Other", None, "remarks"), ("Other", "   ", "remarks")):
			self.assertIn(text, self.exclude(a, reason=reason, remarks=remarks, ok=False))
		self.assertIn("Select at least one", self.exclude(ok=False))
		self.assertEqual(self.records(a), [])
		self.exclude(a, reason="Other", remarks=" Waiting for documents ")
		self.assertEqual(self.records(a)[0].remarks, "Waiting for documents")

	def test_persists_for_other_users_and_remarks_stay_private(self):
		a = fx.employee("A")
		fx.employee("B")
		frappe.db.commit()
		with as_user("payroll"):
			self.exclude(a, remarks="Private note")
		for user, sees in (("hr", True), ("accounts", True), ("payroll", True), ("hr_user", False)):
			frappe.db.rollback()
			with as_user(user), self.subTest(user):
				answer = self.preview()
				row = next(r for r in answer["review"]["rows"] if r["employee"] == a)
				self.assertEqual((row["category"], row["exclusion"]["reason"]), ("excluded", REASON))
				self.assertEqual("Private note" in json.dumps(answer, default=str), sees)
				if sees:
					self.assertEqual(api.get_exclusion_history(COMPANY, *self.period, a)["data"][0]["remarks"], "Private note")
				else:
					with self.assertRaises(frappe.PermissionError):
						api.get_exclusion_history(COMPANY, *self.period, a)

	def test_only_exclusion_roles_may_change_it(self):
		a, b = fx.employee("A"), fx.employee("B")
		self.exclude(b)
		for user in ("hr_user", "accounts", "nobody"):
			snapshot = self.preview()["snapshot"]
			with as_user(user), self.subTest(user):
				for call in (
					lambda: api.exclude_employees(COMPANY, *self.period, json.dumps([a]), REASON, None, snapshot),
					lambda: api.reinclude_employee(COMPANY, *self.period, b, snapshot),
					lambda: api.calculate_pending_employee(COMPANY, *self.period, b),
				):
					with self.assertRaises(frappe.PermissionError):
						call()
		self.assertEqual((self.records(a), [x.status for x in self.records(b)]), ([], ["Excluded"]))
		for user in ("payroll", "hr", "system"):
			with as_user(user), self.subTest(user):
				self.exclude(a)
				self.reinclude(a)

	def test_wrong_company_and_company_isolation(self):
		a, other = fx.employee("A"), fx.employee("Other", company=OTHER)
		self.assertIn("not payable in this company", self.exclude(a, other, ok=False))
		self.assertEqual(self.records(a), [])  # all or nothing
		self.exclude(other, company=OTHER)
		self.assertEqual(self.review()["counts"]["excluded"], 0)
		self.assertEqual(self.preview(fx.month(-1))["review"]["counts"]["excluded"], 0)  # other months are not affected
		self.allow("payroll", "Company", OTHER)
		with as_user("payroll"):
			for call in (
				lambda: api.exclude_employees(COMPANY, *self.period, json.dumps([a]), REASON),
				lambda: api.get_exclusion_history(COMPANY, *self.period, a),
				lambda: api.reinclude_employee(COMPANY, *self.period, a),
			):
				with self.assertRaises(frappe.PermissionError):
					call()

	def test_employee_without_structure_or_already_excluded(self):
		a, missing = fx.employee("A"), fx.employee("Missing", base=None)
		self.assertIn("not payable", self.exclude(missing, ok=False))
		self.exclude(a)
		self.assertIn("already excluded", self.exclude(a, ok=False))
		self.assertEqual(len(self.records(a)), 1)

	def test_eligibility_changes_between_operations(self):
		a = fx.employee("A")
		self.exclude(a)
		snapshot = self.preview()["snapshot"]
		frappe.db.set_value("Salary Structure", fx.STRUCTURE, "is_active", "No")
		frappe.db.commit()
		self.assertIn("changed", self.reinclude(a, ok=False, snapshot=snapshot))
		self.assertIn("cannot be paid", self.reinclude(a, ok=False))
		self.assertEqual(self.categories(), {a: "excluded"})

	def test_stale_preview(self):
		a, b = fx.employee("A"), fx.employee("B")
		old = self.preview()
		self.exclude(a)
		self.assertIn("changed", self.exclude(b, snapshot=old["snapshot"], ok=False))
		self.assertIn("changed", self.generate(ok=False, eligibility_snapshot=old["snapshot"]))
		self.assertIn("changed", self.answer(api.exclude_employees(COMPANY, *self.period, json.dumps([b]), REASON), False))
		self.assertEqual(frappe.db.count("Salary Slip", {"company": COMPANY}), 0)

	def test_native_payroll_cannot_pay_an_excluded_employee(self):
		a, b = fx.employee("A"), fx.employee("B")
		self.exclude(a)
		with self.assertRaisesRegex(frappe.ValidationError, "excluded from this payroll"):
			self.native_slip(a).insert()
		frappe.db.rollback()
		self.native_slip(b).insert()
		self.native_slip(a, fx.month(-1)).insert()
		frappe.db.rollback()


class TestDrafts(ExclusionCase):
	def test_exclude_positive_draft(self):
		a, b = fx.employee("A"), fx.employee("B", base=60000)
		entry = self.generate()["payroll_entry"]
		slip, other = self.slip(a), frappe.get_doc("Salary Slip", self.slip(b)).as_dict()
		r = self.exclude(a)
		self.assertEqual((r["review"]["counts"]["ready"], r["review"]["counts"]["excluded"], r["review"]["payable"]["net_pay"]), (1, 1, 59400))
		x = self.records(a)[0]
		self.assertEqual((x.stage, x.payroll_entry, x.salary_slip), ("Draft Salary Slip", entry, slip))
		kept = frappe.get_doc("Salary Slip", slip)
		self.assertEqual((kept.docstatus, kept.status, kept.net_pay, kept.payroll_entry), (2, "Cancelled", 49500, entry))
		with extensions.service(), self.assertRaises(frappe.ValidationError):
			kept.submit()
		frappe.db.rollback()
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc("Salary Slip", slip, ignore_permissions=True)
		frappe.db.rollback()
		self.assertEqual(frappe.get_doc("Salary Slip", self.slip(b)).as_dict(), other)
		self.assertEqual([e.employee for e in frappe.get_doc("Payroll Entry", entry).employees], [a, b])  # native document unchanged
		self.check_totals()

	def test_bulk_exclusion_and_everybody(self):
		people = [fx.employee(n) for n in "ABCD"]
		entry = self.generate()["payroll_entry"]
		self.exclude(*people[:3])
		self.assertEqual(self.review()["counts"]["excluded"], 3)
		self.assertEqual([len(self.records(p)) for p in people], [1, 1, 1, 0])
		self.exclude(people[3])
		r = self.check_totals()
		self.assertEqual((r["counts"]["excluded"], r["payable"]["net_pay"]), (4, 0))
		self.assertEqual(self.preview()["payroll"]["runs"][0]["status"], "empty")
		self.assertIn("Every payable employee is excluded", self.generate(ok=False))
		self.reinclude(people[0])
		self.assertEqual(frappe.db.get_value("Salary Slip", self.slip(people[0]), "payroll_entry"), entry)
		self.assertEqual(frappe.db.count("Payroll Entry", {"company": COMPANY}), 1)

	def test_bulk_failure_saves_nothing(self):
		people = [fx.employee(n) for n in "ABC"]
		self.generate()
		real, calls = corrections._discard, []

		def broken(name):
			calls.append(name)
			if len(calls) == 3:
				raise RuntimeError("disk full")
			real(name)

		with mock.patch.object(corrections, "_discard", broken):
			self.assertIn("Nothing was changed", self.exclude(*people, ok=False))
		self.assertEqual(frappe.db.count("Payroll Exclusion", {"company": COMPANY}), 0)
		self.assertEqual(frappe.db.count("Salary Slip", {"company": COMPANY, "docstatus": 0}), 3)
		self.assertFalse(lock.is_locked(COMPANY) or extensions.in_service())

	def test_reinclude_gives_an_identical_new_draft(self):
		a = fx.employee("A")
		fx.employee("B")
		entry = self.generate()["payroll_entry"]
		first = self.slip(a)
		amounts, before = drafts._amounts(frappe.get_doc("Salary Slip", first).as_dict()), fx.fingerprint()
		for _cycle in range(3):
			old = self.slip(a)
			self.exclude(a)
			self.assertIsNone(self.slip(a))
			self.reinclude(a)
			new = self.slip(a)
			self.assertNotEqual(new, old)
			doc = frappe.get_doc("Salary Slip", new)
			self.assertEqual((drafts._amounts(doc.as_dict()), doc.payroll_entry), (amounts, entry))
			self.assertEqual((self.records(a)[-1].salary_slip, self.records(a)[-1].replacement_slip), (old, new))
		self.assertEqual([x.status for x in self.records(a)], ["Re-included"] * 3)
		self.assertEqual(frappe.db.count("Salary Slip", {"employee": a, "docstatus": 2}), 3)
		self.assertEqual(fx.fingerprint(), before)
		self.assertEqual(self.check_totals()["counts"]["ready"], 2)

	def test_reincluded_after_drafts_when_excluded_before_them(self):
		a, _b = fx.employee("A"), fx.employee("B")
		self.exclude(a)
		main = self.generate()["payroll_entry"]
		self.reinclude(a)
		entry = frappe.get_doc("Payroll Entry", frappe.db.get_value("Salary Slip", self.slip(a), "payroll_entry"))
		self.assertEqual((entry.st_original_entry, [e.employee for e in entry.employees]), (main, [a]))
		self.assertEqual((self.records(a)[0].status, self.records(a)[0].supplementary_slip), ("Re-included", None))
		self.check_totals()

	def test_reinclude_before_submission_only(self):
		a, _b = fx.employee("A"), fx.employee("B")
		entry = self.generate()["payroll_entry"]
		self.exclude(a)
		fx.complete(entry)
		self.assertIn("supplementary", self.reinclude(a, ok=False))

	def test_failed_reinclusion_keeps_the_exclusion(self):
		a, _b = fx.employee("A"), fx.employee("B")
		self.generate()
		self.exclude(a)
		with mock.patch.object(drafts, "_new_slip", side_effect=frappe.ValidationError("Attendance is broken")):
			self.assertIn("Attendance is broken", self.reinclude(a, ok=False))
		self.assertEqual((self.categories()[a], self.slip(a), self.records(a)[0].status), ("excluded", None, "Excluded"))
		self.assertFalse(lock.is_locked(COMPANY))

	def test_submitted_and_unmanaged_slips_are_refused(self):
		a, b, c = fx.employee("A"), fx.employee("B"), fx.employee("C")
		self.exclude(b, c)
		fx.complete(self.generate()["payroll_entry"])
		self.assertIn("already submitted", self.exclude(a, ok=False))
		fx.reset()
		people = [fx.employee("L1"), fx.employee("L2")]
		_entry, slips = self.legacy_entry(people)
		self.assertIn("not prepared here", self.exclude(people[0], ok=False))
		self.assertIn("not a draft of this payroll", self.recalculate(people[0], ok=False))
		self.assertEqual(frappe.db.get_value("Salary Slip", slips[0].name, "docstatus"), 0)
		r = self.review()
		self.assertEqual((r["counts"]["other"], r["counts"]["ready"], r["payable"]["net_pay"]), (2, 0, 0))

	def test_recalculate_after_structure_change(self):
		a, b = fx.employee("A"), fx.employee("B")
		self.generate()
		slip, other = self.slip(a), self.slip(b)
		with as_user("hr_user"):
			self.recalculate(a)
		self.assertEqual(self.slip(a), slip)  # same amounts, same draft
		fx.assign(a, 80000, from_date=self.period[0])
		frappe.db.commit()
		self.assertIn("changed", self.recalculate(a, ok=False, snapshot="old"))
		r = self.recalculate(a)
		self.assertEqual(next(x["net_pay"] for x in r["review"]["rows"] if x["employee"] == a), 79200)
		self.assertNotEqual(self.slip(a), slip)
		self.assertEqual((frappe.db.get_value("Salary Slip", slip, "docstatus"), self.slip(b)), (2, other))
		self.check_totals()

	def test_failed_calculation_is_kept_and_can_be_retried_or_excluded(self):
		good, bad, worse = fx.employee("Good"), fx.employee("Bad"), fx.employee("Worse")
		real = drafts._new_slip
		with mock.patch.object(drafts, "_new_slip", lambda entry, employee: real(entry, employee) if employee == good else frappe.throw("Broken")):
			self.generate()
		r = self.review()
		self.assertEqual((r["counts"]["failed"], r["counts"]["ready"]), (2, 1))
		row = next(x for x in r["rows"] if x["employee"] == bad)
		self.assertEqual((row["issue"], row["net_pay"]), ("Broken", None))
		self.assertEqual({p["employee"] for p in r["pending"]}, {bad, worse})
		self.recalculate(bad)
		self.assertEqual(self.categories(), {good: "ready", bad: "ready", worse: "failed"})
		self.exclude(worse)
		self.assertEqual(self.records(worse)[0].stage, "Failed Calculation")
		self.reinclude(worse)
		self.assertEqual(self.check_totals()["counts"]["ready"], 3)

	def test_native_documents_and_later_reversal_ignore_the_excluded(self):
		a, b = fx.employee("A"), fx.employee("B")
		entry = self.generate()["payroll_entry"]
		discarded = self.slip(a)
		self.exclude(a)
		fx.complete(entry)
		doc = frappe.get_doc("Payroll Entry", entry)
		self.assertEqual([s.name for s in doc.get_linked_salary_slips()], [self.slip(b, 1)])
		journal = frappe.get_doc("Journal Entry", frappe.db.get_value("Salary Slip", self.slip(b, 1), "journal_entry"))
		self.assertEqual(journal.total_debit, 50000)  # one salary, not two
		self.assertIsNone(frappe.db.get_value("Salary Slip", discarded, "journal_entry"))
		self.assertEqual({d["employee"] for d in doc.get_salary_slip_details()}, {b})
		with extensions.service():
			doc.flags.ignore_permissions = True
			with self.assertRaises(frappe.LinkExistsError):
				doc.cancel()  # HRMS deletes the slips, but the submission record refers to them
			frappe.db.rollback()
			frappe.db.delete("Payroll Submission Document", {"parenttype": "Payroll Submission"})
			frappe.db.delete("Payroll Submission")
			doc = frappe.get_doc("Payroll Entry", entry)
			doc.flags.ignore_permissions = True
			doc.cancel()  # native reversal of a disposable run
		self.assertEqual(frappe.db.get_value("Salary Slip", discarded, "docstatus"), 2)
		frappe.db.rollback()


class TestAudit(ExclusionCase):
	def test_records_cannot_be_changed_directly(self):
		from frappe.client import set_value

		a = fx.employee("A")
		self.exclude(a)
		name = self.records(a)[0].name
		for user in ("Administrator", "stpt_system@example.com", "stpt_hr@example.com"):
			frappe.set_user(user)
			for call in (
				lambda: set_value("Payroll Exclusion", name, "status", "Resolved"),
				lambda: frappe.delete_doc("Payroll Exclusion", name),
				lambda: frappe.rename_doc("Payroll Exclusion", name, "X"),
				lambda: frappe.copy_doc(frappe.get_doc("Payroll Exclusion", name)).insert(),
			):
				with self.subTest(user), self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
					call()
				frappe.db.rollback()
		frappe.set_user("Administrator")
		self.assertEqual(self.records(a)[0].status, "Excluded")

	def test_database_refuses_a_second_open_exclusion(self):
		a = fx.employee("A")
		self.exclude(a)
		with extensions.service(), self.assertRaises(frappe.UniqueValidationError):
			exclusions.create(company=COMPANY, start_date=self.period[0], end_date=self.period[1], employee=a, stage="Before Drafts", reason=REASON)
		frappe.db.rollback()

	def test_timeline(self):
		a, _b = fx.employee("A"), fx.employee("B")
		self.generate()
		with as_user("payroll"):
			self.exclude(a, reason="Payment on hold", remarks="First")
		with as_user("hr"):
			self.reinclude(a)
			self.exclude(a, reason="Other", remarks="Second")
		with as_user("accounts"):
			events = api.get_exclusion_history(COMPANY, *self.period, a)["data"]
		self.assertEqual([e["event"] for e in events if "xcluded" in e["event"] or "Re-" in e["event"]], ["Excluded", "Re-included", "Excluded"])
		self.assertEqual([e["event"] for e in events].count("Salary slip prepared"), 2)
		self.assertEqual([e["event"] for e in events].count("Salary slip cancelled"), 2)
		self.assertEqual([(e["by"], e["reason"], e["remarks"]) for e in events if e["event"] == "Excluded"],
			[("stpt_payroll@example.com", "Payment on hold", "First"), ("stpt_hr@example.com", "Other", "Second")])
		self.assertEqual([e["on"] for e in events], sorted(e["on"] for e in events))
		self.assertEqual(api.get_exclusion_history(OTHER, *self.period, a)["data"], [])


_WORKER = """
import sys, json, time, frappe
site, user, at, call, args = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4], json.loads(sys.argv[5])
frappe.init(site); frappe.connect(); frappe.set_user(user)
from st_automation.api import payroll as api
time.sleep(max(0, at - time.time()))
r = getattr(api, call)(**args)
print("ANSWER " + json.dumps([r["status"], r["message"]]))
"""


class TestConcurrency(ExclusionCase):
	def together(self, *calls):
		import time

		at = time.time() + 6
		workers = [subprocess.Popen([sys.executable, "-W", "ignore", "-c", _WORKER, frappe.local.site, "stpt_hr@example.com", str(at), call, json.dumps(args)],
			stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for call, args in calls]
		answers = []
		for w in workers:
			out, err = w.communicate(timeout=100)
			line = next((x for x in out.splitlines() if x.startswith("ANSWER ")), None)
			self.assertTrue(line, err[-600:])
			answers.append(json.loads(line[7:]))
		frappe.db.rollback()
		return answers

	def setUp(self):
		super().setUp()
		self.people = [fx.employee(n) for n in "ABCDEF"]
		frappe.db.commit()
		self.period_args = dict(company=COMPANY, start_date=self.period[0], end_date=self.period[1])

	def test_same_exclusion_twice(self):
		self.generate()
		args = {**self.period_args, "employees": json.dumps([self.people[0]]), "reason": REASON, "snapshot": self.preview()["snapshot"]}
		answers = self.together(*[("exclude_employees", args)] * 3)
		self.assertEqual(sorted(a[0] for a in answers), ["error", "error", "success"], answers)
		self.assertEqual(len(self.records(self.people[0])), 1)

	def test_exclusion_and_generation(self):
		p = self.preview()
		answers = self.together(
			("run_payroll_and_report", {**self.period_args, "eligibility_snapshot": p["snapshot"], "acknowledged_excluded": "[]"}),
			("exclude_employees", {**self.period_args, "employees": json.dumps([self.people[0]]), "reason": REASON, "snapshot": p["snapshot"]}))
		self.assertEqual(sorted(a[0] for a in answers), ["error", "success"], answers)
		excluded = answers[1][0] == "success"
		self.assertEqual(frappe.db.count("Salary Slip", {"company": COMPANY}), 0 if excluded else 6)
		self.assertEqual(len(self.records(self.people[0])), int(excluded))


class TestLoans(ExclusionCase):
	def test_no_loan_or_ledger_effect(self):
		"""Principal, schedules, demands, penalties, ledger: checksums of every table stay the same."""
		a, _b = fx.employee("A"), fx.employee("B")
		loan = fx.loan(a, posted=False)  # Lending still has to raise the demands
		principal = frappe.db.get_value("Loan", loan, ["loan_amount", "disbursed_amount", "total_principal_paid", "status"])
		frappe.db.commit()
		self.generate()
		before = fx.fingerprint()
		first = frappe.get_doc("Salary Slip", self.slip(a))
		self.assertGreater(first.total_loan_repayment, 0)
		for _cycle in range(2):
			self.exclude(a, reason="Loan repayment issue")
			self.assertEqual(fx.fingerprint(), before)
			self.reinclude(a)
			self.assertEqual(fx.fingerprint(), before)
			again = frappe.get_doc("Salary Slip", self.slip(a))
			self.assertEqual(drafts._amounts(again.as_dict()), drafts._amounts(first.as_dict()))  # no penalty twice
		self.assertEqual(frappe.db.get_value("Loan", loan, ["loan_amount", "disbursed_amount", "total_principal_paid", "status"]), principal)
		self.check_totals()

	def test_negative_pay(self):
		a, _b = fx.employee("A"), fx.employee("B")
		loan = fx.loan(a, 300000, 12)  # two instalments are more than the salary, one is not
		self.generate()
		r = self.check_totals()
		self.assertEqual((r["counts"]["held"], r["counts"]["ready"]), (1, 1))
		row = next(x for x in r["rows"] if x["employee"] == a)
		self.assertIn("loan repayment", row["issue"])
		calc = api.get_salary_calculation(row["salary_slip"])["data"]
		self.assertEqual((calc["loans"][0]["loan"], calc["net_pay"]), (loan, row["net_pay"]))
		self.assertAlmostEqual(calc["gross_pay"] - calc["regular_deduction"] - calc["loan_repayment"], calc["net_pay"], places=2)
		with as_user("hr_user"):
			self.assertIsNone(api.get_salary_calculation(row["salary_slip"])["data"]["loans"][0]["loan"])
		self.exclude(a, reason="Negative net pay")
		r = self.check_totals()
		self.assertEqual((r["counts"]["held"], r["counts"]["excluded"]), (0, 1))
		self.reinclude(a)
		self.assertEqual(self.categories()[a], "held")  # still negative
		with extensions.service(), self.assertRaises(frappe.ValidationError):
			frappe.get_doc("Salary Slip", self.slip(a)).submit()
		frappe.db.rollback()
		# The loan is corrected: a repayment brings the demand down.
		from lending.loan_management.doctype.loan_repayment.loan_repayment import create_repayment_entry
		overdue = sum(flt(d) for d in frappe.get_all("Loan Demand", {"loan": loan, "docstatus": 1}, pluck="outstanding_amount"))
		create_repayment_entry(loan, a, COMPANY, now_datetime(), fx.PRODUCT, "Normal Repayment", None, None, overdue).submit()
		frappe.db.commit()
		self.recalculate(a)
		self.assertEqual(self.categories()[a], "ready")
		self.check_totals()

	def test_original_issue_with_seven_employees(self):
		"""Six positive slips and one with 50,100 gross, a repayment of 22,722,041 and -22,671,941 net."""
		nets = [30000, 32500.50, 34000, 35425.23, 36999.50, 37000]
		self.assertEqual(round(sum(nets), 2), 205925.23)
		structure = self.plain_structure()
		people = [fx.employee(f"P{i}", base=n, structure=structure) for i, n in enumerate(nets)]
		debtor = fx.employee("Debtor", base=50100, structure=structure)
		self.addCleanup(lambda: (frappe.db.set_value("Loan Product", fx.PRODUCT, "rate_of_interest", 12), frappe.db.commit(), frappe.clear_cache()))
		frappe.db.set_value("Loan Product", fx.PRODUCT, "rate_of_interest", 0)
		frappe.clear_cache()
		loan = fx.loan(debtor, 22722041, 1, first_due=str(get_last_day(self.period[0])), rate=0)
		saved = frappe.get_doc("Loan", loan).as_dict()
		before = fx.fingerprint()
		self.generate()
		r = self.check_totals()
		self.assertEqual((r["counts"]["ready"], r["counts"]["held"]), (6, 1))
		held = next(x for x in r["rows"] if x["category"] == "held")
		self.assertEqual((held["employee"], held["gross_pay"], held["loan_repayment"], held["net_pay"]), (debtor, 50100, 22722041, -22671941))
		self.assertEqual(r["payable"]["net_pay"], 205925.23)
		r = self.exclude(debtor, reason="Negative net pay")["review"]
		self.assertEqual((r["counts"]["ready"], r["counts"]["excluded"], r["counts"]["held"]), (6, 1, 0))
		self.assertEqual((r["payable"]["net_pay"], r["payable"]["loan_repayment"]), (205925.23, 0))
		self.assertEqual({x["employee"] for x in r["rows"] if x["category"] == "ready"}, set(people))
		self.assertEqual(frappe.get_doc("Loan", loan).as_dict(), saved)
		self.assertEqual(fx.fingerprint(), before)
		self.check_totals()

	def plain_structure(self):
		name = "STPT Plain"
		if not frappe.db.exists("Salary Structure", name):
			s = frappe.get_doc({"doctype": "Salary Structure", "__newname": name, "company": COMPANY, "currency": "INR", "is_active": "Yes", "payroll_frequency": "Monthly",
				"earnings": [{"salary_component": "STPT Basic", "abbr": "STB", "amount_based_on_formula": 1, "formula": "base", "depends_on_payment_days": 1}]}).insert()
			s.submit()
		return name
