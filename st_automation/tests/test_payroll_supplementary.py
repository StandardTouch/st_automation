"""Phase 2: pending employees, supplementary payroll, background runs and the permission report.

Official submission is still switched off. `payroll_fixtures.complete` finishes a main payroll with the
native HRMS functions so that supplementary payroll can be tested. Destructive, see test_payroll_integration.
"""
import json
from unittest import mock

import frappe

from st_automation.api import payroll as api
from st_automation.payroll import access, drafts, jobs, readiness
from st_automation.tests import payroll_fixtures as fx
from st_automation.tests.payroll_fixtures import COMPANY, OTHER, as_user
from st_automation.tests.test_payroll_exclusions import ExclusionCase

setUpModule = fx.set_up_module


class SupplementaryCase(ExclusionCase):
	def supplementary(self, *employees, **over):
		return self.generate(employees=json.dumps(employees), acknowledged_excluded=[], **over)

	def pending(self):
		return {p["employee"]: p for p in self.review()["pending"]}

	def snapshot_of_run(self, entry):
		return {d: frappe.db.sql(f"select * from `tab{d}` where {f} = %s order by name", entry) for d, f in (("Payroll Entry", "name"), ("Salary Slip", "payroll_entry"), ("Payroll Employee Detail", "parent"))}


class TestSupplementary(SupplementaryCase):
	def test_selected_pending_employees_in_several_runs(self):
		main_person, a, b, c = (fx.employee(n) for n in ("Main", "A", "B", "C"))
		self.exclude(a)
		main = self.generate()["payroll_entry"]
		self.exclude(b, c)
		self.assertIn("officially completed", self.supplementary(a, ok=False))
		self.assertFalse(any(p["can_select"] for p in self.pending().values()))
		fx.complete(main)
		before, loans = self.snapshot_of_run(main), fx.fingerprint()
		pending = self.pending()
		self.assertEqual(set(pending), {a, b, c})
		self.assertEqual((pending[a]["original_entry"], pending[a]["can_select"], pending[a]["resolution"]), (main, True, "Excluded"))
		calc = api.calculate_pending_employee(COMPANY, *self.period, a)
		self.assertEqual((calc["status"], calc["data"]["net_pay"]), ("success", 49500))

		first = self.supplementary(a)
		self.assertEqual((first["created"], first["run_type"]), (1, "Supplementary"))
		entry = frappe.get_doc("Payroll Entry", first["payroll_entry"])
		self.assertEqual((entry.st_original_entry, [e.employee for e in entry.employees]), (main, [a]))
		x = self.records(a)[0]
		self.assertEqual((x.status, x.supplementary_entry, x.supplementary_slip), ("Supplementary Drafted", entry.name, self.slip(a)))
		self.assertEqual(self.pending()[a]["resolution"], "Supplementary draft prepared")  # not resolved by a draft
		self.assertFalse(self.pending()[a]["can_select"])
		self.assertEqual(self.review()["counts"]["submitted"], 1)
		self.assertEqual(self.check_totals()["payable"]["net_pay"], 49500)

		second = self.supplementary(b, c)
		self.assertEqual((second["created"], frappe.db.get_value("Payroll Entry", second["payroll_entry"], "st_original_entry")), (2, main))
		self.assertEqual(self.snapshot_of_run(main), before)
		self.assertEqual(fx.fingerprint(), loans)
		self.assertEqual({r["employee"] for r in second["rows"]}, {main_person, a, b, c})

	def test_refusals(self):
		main_person, a, other = fx.employee("Main"), fx.employee("A"), fx.employee("Other", company=OTHER)
		main = self.generate()["payroll_entry"]
		self.exclude(a)
		fx.complete(main)
		for people in ((main_person,), (a, main_person), (other,), ("NOBODY",)):
			self.assertIn("Not available", self.supplementary(*people, ok=False))
		for nobody in ("[]", []):  # never read as "everybody"
			self.assertIn("Select at least one", self.generate(employees=nobody, ok=False))
		snapshot = self.preview()["snapshot"]
		for user in ("hr_user", "accounts"):
			with as_user(user), self.subTest(user), self.assertRaises(frappe.PermissionError):
				api.run_payroll_and_report(COMPANY, *self.period, eligibility_snapshot=snapshot, employees=json.dumps([a]))
		self.supplementary(a)
		self.assertIn("changed", self.supplementary(a, eligibility_snapshot=snapshot, ok=False))
		self.assertIn("Not available", self.supplementary(a, ok=False))
		self.assertEqual(frappe.db.count("Salary Slip", {"employee": a, "docstatus": ["<", 2]}), 1)

	def test_employee_missing_from_the_run_must_be_selected(self):
		fx.employee("Main")
		late = fx.employee("Late", base=None)
		self.assertNotIn(late, self.pending())
		main = self.generate()["payroll_entry"]
		self.assertEqual(self.pending()[late]["reason"], "Missing salary structure")
		fx.complete(main)
		fx.assign(late, 40000)
		frappe.db.commit()
		row = self.pending()[late]
		self.assertEqual((row["reason"], row["can_select"], row["eligibility"]), ("Salary structure was assigned after the payroll was prepared", True, "Eligible"))
		self.assertIn("Select the employees", self.generate(ok=False))
		self.assertEqual(self.supplementary(late)["created"], 1)

	def test_supplementary_draft_excluded_and_prepared_again(self):
		fx.employee("Main")
		a = fx.employee("A")
		main = self.generate()["payroll_entry"]
		self.exclude(a)
		fx.complete(main)
		first = self.supplementary(a)["payroll_entry"]
		fx.assign(a, 60000, from_date=self.period[0])
		frappe.db.commit()
		self.recalculate(a)
		self.assertEqual(self.records(a)[0].supplementary_slip, self.slip(a))
		self.exclude(a, reason="Payment on hold")
		self.assertEqual([(x.status, x.stage, x.payroll_entry) for x in self.records(a)],
			[("Excluded Again", "Draft Salary Slip", main), ("Excluded", "Supplementary Draft", first)])
		second = self.supplementary(a)["payroll_entry"]
		self.assertNotEqual(second, first)
		self.assertEqual(frappe.db.get_value("Payroll Entry", second, "st_original_entry"), main)
		self.assertEqual(self.records(a)[1].status, "Supplementary Drafted")

	def test_failed_supplementary_calculation_stays_pending(self):
		fx.employee("Main")
		a, b = fx.employee("A"), fx.employee("B")
		main = self.generate()["payroll_entry"]
		self.exclude(a, b)
		fx.complete(main)
		real = drafts._new_slip
		with mock.patch.object(drafts, "_new_slip", lambda entry, e: real(entry, e) if e == a else frappe.throw("Broken")):
			r = self.supplementary(a, b)
		self.assertEqual((r["created"], [f["employee"] for f in r["failed"]]), (1, [b]))
		self.assertEqual(([x.status for x in self.records(b)], self.categories()[b]), (["Excluded"], "excluded"))

	def test_loans_are_deducted_once(self):
		fx.employee("Main")
		a = fx.employee("A")
		fx.loan(a)
		main = self.generate()["payroll_entry"]
		expected = frappe.db.get_value("Salary Slip", self.slip(a), "total_loan_repayment")
		self.exclude(a)
		fx.complete(main)
		before = fx.fingerprint()
		self.supplementary(a)
		self.assertEqual(frappe.db.get_value("Salary Slip", self.slip(a), "total_loan_repayment"), expected)
		self.assertEqual(fx.fingerprint(), before)


class TestJobs(SupplementaryCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.cache.delete_value, jobs._key(COMPANY))
		self.people = [fx.employee(n) for n in "ABC"]
		frappe.db.commit()
		self.queue, self.workers = [], [object()]
		for patch in (mock.patch.object(jobs, "_WEB_SECONDS", 0), mock.patch.object(jobs, "is_job_enqueued", lambda job: True),
				mock.patch.object(jobs, "get_workers", lambda queue: self.workers),
				mock.patch.object(jobs.frappe, "enqueue", lambda method, **kw: self.queue.append(kw) if method == "st_automation.payroll.jobs.run" else None)):
			patch.start()
			self.addCleanup(patch.stop)

	def work(self, user="hr"):
		kw = self.queue.pop()
		with as_user(user):
			jobs.run(kw["job"], kw["request"])
		return jobs.state(COMPANY)

	def test_queued_run_never_recreates_an_excluded_employee(self):
		self.generate()
		self.assertIn("already being processed", self.exclude(self.people[0], ok=False))
		self.assertIn("already being processed", self.reinclude(self.people[0], ok=False))
		# Even if the state in Redis is lost, the snapshot stops the old request.
		frappe.cache.delete_value(jobs._key(COMPANY))
		self.exclude(self.people[0])
		self.assertEqual(self.work()["status"], "failed")
		self.assertIn("confirm again", jobs.state(COMPANY)["error"])
		self.assertEqual(frappe.db.count("Salary Slip", {"company": COMPANY}), 0)
		self.generate()
		self.assertEqual(self.work()["status"], "done")
		self.assertIsNone(self.slip(self.people[0]))

	def test_no_worker(self):
		self.workers = []
		job = self.generate()["job"]
		seen = api.get_payroll_progress(COMPANY)["data"]["job"]
		self.assertTrue(seen["no_worker"])
		self.assertIn("No background worker", seen["stage"])
		self.assertEqual((seen["status"], seen["done"]), ("queued", 0))
		with as_user("accounts"), self.assertRaises(frappe.PermissionError):
			api.cancel_payroll_job(COMPANY)
		with mock.patch.object(jobs, "get_job", return_value=mock.Mock(is_started=True)):
			self.assertEqual(api.cancel_payroll_job(COMPANY)["status"], "error")
		self.assertEqual(api.cancel_payroll_job(COMPANY)["status"], "success")
		self.assertEqual(jobs.state(COMPANY)["status"], "cancelled")
		self.assertEqual(self.work()["status"], "cancelled")  # a worker that still finds it does nothing
		self.assertEqual(frappe.db.count("Salary Slip", {"company": COMPANY}), 0)
		self.exclude(self.people[0])
		self.assertNotEqual(self.generate()["job"]["id"], job["id"])
		self.assertEqual(self.work()["done"], 2)
		self.assertEqual(api.cancel_payroll_job(COMPANY)["status"], "error")

	def test_worker_checks_supplementary_permission_again(self):
		self.addCleanup(fx.restore_access)
		with mock.patch.object(jobs, "_WEB_SECONDS", 99):
			main = self.generate()["payroll_entry"]
		self.exclude(self.people[0])
		fx.complete(main)
		with as_user("payroll"):
			self.supplementary(self.people[0])
		fx.set_roles("payroll", "HR User")
		self.assertEqual(self.work("payroll")["status"], "failed")
		self.assertEqual(self.records(self.people[0])[0].status, "Excluded")
		fx.restore_access()
		with as_user("payroll"):
			self.supplementary(self.people[0])
		self.assertEqual(self.work("payroll")["status"], "done")
		self.assertEqual(self.records(self.people[0])[0].supplementary_by, "stpt_payroll@example.com")


class TestReadiness(SupplementaryCase):
	def test_report(self):
		fx.employee("A", user_id="stpt_hr@example.com")  # ERPNext creates the Employee User Permission
		b = fx.employee("B")
		self.addCleanup(fx.restore_access)
		self.allow("payroll", "Company", OTHER)
		self.allow("system", "Employee", b, "Leave Application")
		before = frappe.get_all("User Permission", fields=["*"], order_by="name")
		rows = {(r["user"].split("@")[0][5:], r["company"]): r for r in readiness.rows() if r["user"].startswith("stpt_")}
		self.assertNotIn(("nobody", COMPANY), rows)
		answer = lambda key: "".join(rows[key][o][0] for o in readiness.OPERATIONS)  # noqa: E731
		self.assertEqual(answer(("hr", COMPANY)), "NNNNN")
		self.assertEqual(rows[("hr", COMPANY)]["employee_limits"], "Own employee record only")
		self.assertIn("Contact your System Manager", rows[("hr", COMPANY)]["reason"])
		self.assertIn("Employee User Permission", rows[("hr", COMPANY)]["recommendation"])
		self.assertEqual((answer(("payroll", COMPANY)), answer(("payroll", OTHER))), ("NNNNN", "YYYYN"))
		self.assertEqual((answer(("system", COMPANY)), rows[("system", COMPANY)]["document_limits"]), ("YYYYY", "Employee for Leave Application"))
		self.assertEqual((answer(("hr_user", COMPANY)), answer(("accounts", COMPANY))), ("YYNNN", "YNNNN"))
		# The report says what really happens.
		for (user, company), row in rows.items():
			with as_user(user), self.subTest((user, company)):
				for operation in readiness.OPERATIONS:
					try:
						access.require_payroll(operation, company)
						really = "Yes"
					except frappe.PermissionError:
						really = "No"
					self.assertEqual(row[operation], really)
		self.assertEqual(frappe.get_all("User Permission", fields=["*"], order_by="name"), before)

	def test_only_system_manager_opens_it(self):
		from frappe.desk.query_report import run

		with as_user("system"):
			self.assertTrue(run("Payroll Permission Readiness", {"company": COMPANY})["result"])
		for user in ("hr", "payroll", "hr_user", "accounts", "nobody"):
			with as_user(user), self.subTest(user), self.assertRaises(frappe.PermissionError):
				run("Payroll Permission Readiness", {"company": COMPANY})
