"""Payroll period rules, one set of amounts everywhere, detecting later changes, background jobs."""
import re
from unittest import mock

import frappe
from frappe.utils import add_days, flt, getdate, nowdate

from st_automation.api import payroll as api
from st_automation.payroll import drafts, extensions, jobs, lock, period
from st_automation.tests import payroll_fixtures as fx
from st_automation.tests.payroll_fixtures import COMPANY, OTHER, PayrollCase, as_user

setUpModule = fx.set_up_module


class TestPeriod(PayrollCase):
	def check(self, start, end, today="2026-06-15"):
		with fx.today_is(today):
			try:
				return tuple(map(str, period.month(start, end)))
			except frappe.ValidationError as e:
				return str(e)

	def test_valid_months(self):
		for start, end, today in (
			("2026-06-01", "2026-06-30", "2026-06-15"), ("2026-07-01", "2026-07-31", "2026-06-30"), ("2024-02-01", "2024-02-29", "2026-06-15"),
			("2025-02-01", "2025-02-28", "2026-06-15"), ("2027-01-01", "2027-01-31", "2026-12-01"), ("2026-12-01", "2026-12-31", "2027-01-31"),
			("2028-02-01", "2028-02-29", "2028-01-31"),
		):
			self.assertEqual(self.check(start, end, today), (start, end))

	def test_everything_else_is_refused(self):
		for start, end, today, reason in (
			("2026-06-02", "2026-06-30", "2026-06-15", "one full calendar month"), ("2026-06-01", "2026-06-29", "2026-06-15", "one full calendar month"),
			("2026-06-01", "2026-07-31", "2026-06-15", "one full calendar month"), ("2024-02-01", "2024-02-28", "2026-06-15", "one full calendar month"),
			("2025-12-15", "2026-01-14", "2026-06-15", "one full calendar month"), ("2026-06-30", "2026-06-01", "2026-06-15", "ends before"),
			("2025-02-01", "2025-02-29", "2026-06-15", "valid start and end"), ("2026-13-01", "2026-13-31", "2026-06-15", "valid start and end"),
			("junk", "2026-06-30", "2026-06-15", "valid start and end"), (None, "2026-06-30", "2026-06-15", "valid start and end"),
			("", "", "2026-06-15", "valid start and end"), ("2026-08-01", "2026-08-31", "2026-06-30", "next month only"),
			("2027-02-01", "2027-02-28", "2026-12-31", "next month only"),
		):
			with self.subTest(start=start, end=end):
				self.assertIn(reason, self.check(start, end, today))

	def test_every_operation_uses_it(self):
		fx.employee("A")
		frappe.db.commit()
		start, end = self.period
		for bad in ((start, add_days(end, -1)), (add_days(start, 1), end), (end, start), fx.month(2)):
			with self.subTest(bad):
				self.assertEqual(api.get_payroll_eligibility(COMPANY, *bad)["status"], "error")
				self.assertEqual(api.run_payroll_and_report(COMPANY, *bad)["status"], "error")
				with self.assertRaises(frappe.ValidationError):
					drafts.generate(COMPANY, *bad, snapshot="x")
		entry = self.generate()["payroll_entry"]
		frappe.db.set_value("Payroll Entry", entry, "end_date", add_days(end, -1))
		self.assertIn("one full calendar month", api.submit_payroll(entry, "x", 1)["message"])
		self.assertEqual(frappe.db.count("Payroll Entry", {"company": COMPANY}), 1)

	def test_leap_february_and_new_year_payroll(self):
		for today, month, working in (("2028-02-10", ("2028-02-01", "2028-02-29"), 29), ("2026-12-28", ("2027-01-01", "2027-01-31"), 31)):
			with self.subTest(today), fx.today_is(today):
				if not frappe.db.exists("Fiscal Year", {"year_start_date": ["<=", month[0]], "year_end_date": [">=", month[1]]}):
					fx.setup_site()
				fx.reset()
				fx.employee("A")
				r = self.generate(month)
				self.assertEqual(flt(frappe.db.get_value("Salary Slip", r["rows"][0]["salary_slip"], "total_working_days")), working)


class TestOneSetOfAmounts(PayrollCase):
	def test_slip_print_review_and_dashboard_agree(self):
		fx.loan(fx.employee("Borrower"))
		fx.employee("Plain", base=33333.33)
		r = self.generate()
		for row in r["rows"]:
			slip = frappe.get_doc("Salary Slip", row["salary_slip"])
			self.assertEqual((row["gross_pay"], row["loan_repayment"], row["net_pay"]), (slip.gross_pay, slip.total_loan_repayment, slip.net_pay))
			self.assertEqual(slip.st_projected_loan, slip.total_loan_repayment)
			self.assertAlmostEqual(slip.net_pay, slip.gross_pay - slip.total_deduction - slip.total_loan_repayment, 2)
			self.assertAlmostEqual(row["total_deduction"], slip.total_deduction + slip.total_loan_repayment, 2)
			html = api.get_salary_slip_print_html(slip.name)["data"]["html"]
			text = re.sub(r"<[^>]+>", " ", html)
			self.assertIn(frappe.format_value(slip.net_pay, slip.meta.get_field("net_pay"), slip).split()[-1], text)
			self.assertIn("draft", text.lower())
		today = getdate(self.period[0])
		dash = api.get_payroll_dashboard_summary(COMPANY, today.month, today.year)["data"]
		self.assertEqual({k: dash[k] for k in ("total_gross", "total_deductions", "total_net_payout", "currency", "precision")},
			{k: r[k] for k in ("total_gross", "total_deductions", "total_net_payout", "currency", "precision")})
		self.assertAlmostEqual(r["total_net_payout"], sum(x["net_pay"] for x in r["rows"]), 2)

	def test_precision_comes_from_the_settings(self):
		fx.employee("A", base=33333.333)
		frappe.db.set_default("currency_precision", 3)
		frappe.db.commit()
		frappe.clear_cache()
		try:
			r = self.generate()
			self.assertEqual(r["precision"], 3)
			self.assertEqual(r["rows"][0]["net_pay"], frappe.db.get_value("Salary Slip", r["rows"][0]["salary_slip"], "net_pay"))
			self.assertEqual(r["total_net_payout"], round(r["rows"][0]["net_pay"], 3))
		finally:
			frappe.db.set_default("currency_precision", "")
			frappe.db.commit()
			frappe.clear_cache()


class TestChangedAmounts(PayrollCase):
	"""Every source the reviewer relied on. Submission will refuse a run that has changes."""

	def setUp(self):
		super().setUp()
		self.person = fx.employee("Borrower", holiday_list="STPT Holidays")
		self.loan = fx.loan(self.person)
		self.entry = self.generate()["payroll_entry"]

	def changed(self):
		before = fx.fingerprint(), frappe.db.count("Salary Slip")
		changes = drafts.changed_amounts(self.entry)
		self.assertEqual((fx.fingerprint(), frappe.db.count("Salary Slip")), before)
		return set(changes[0]["changes"]) if changes else set()

	def test_nothing_changed(self):
		self.assertEqual(self.changed(), set())
		self.assertEqual(self.changed(), set())

	def test_assignment_amount(self):
		frappe.db.set_value("Salary Structure Assignment", {"employee": self.person}, "base", 51000)
		frappe.db.commit()
		self.assertIn("earnings: STPT Basic", self.changed())

	def test_structure_amount(self):
		row = frappe.db.get_value("Salary Detail", {"parent": fx.STRUCTURE, "parentfield": "deductions"})
		frappe.db.set_value("Salary Detail", row, "formula", "STB * 0.02")
		frappe.db.commit()
		frappe.clear_cache()
		try:
			self.assertIn("deductions: STPT PF", self.changed())
		finally:
			frappe.db.set_value("Salary Detail", row, "formula", "STB * 0.01")
			frappe.db.commit()
			frappe.clear_cache()

	def test_additional_salary_and_incentive(self):
		frappe.get_doc({"doctype": "Additional Salary", "employee": self.person, "company": COMPANY, "salary_component": "STPT Fine",
			"amount": 450, "payroll_date": self.period[1], "currency": "INR", "overwrite_salary_structure_amount": 0}).insert().submit()
		api.quick_add_incentive(self.person, 700, "STPT Bonus", self.period[1])
		self.assertLessEqual({"deductions: STPT Fine", "earnings: STPT Bonus", "net_pay"}, self.changed())

	def test_unpaid_leave(self):
		leave_type = fx._once("Leave Type", "STPT Unpaid", leave_type_name="STPT Unpaid", is_lwp=1)
		frappe.get_doc({"doctype": "Leave Application", "employee": self.person, "leave_type": leave_type, "company": COMPANY, "status": "Approved",
			"from_date": self.period[0], "to_date": add_days(self.period[0], 1), "posting_date": self.period[0], "leave_approver": "Administrator"}
		).insert(ignore_permissions=True).submit()
		frappe.db.commit()
		try:
			self.assertLessEqual({"leave_without_pay", "payment_days", "net_pay"}, self.changed())
		finally:
			self.clear("Leave Application", "Attendance")

	def test_attendance_and_payroll_settings(self):
		doc = frappe.get_doc({"doctype": "Attendance", "employee": self.person, "company": COMPANY, "attendance_date": self.period[0], "status": "Absent"})
		doc.insert()
		doc.submit()
		frappe.db.commit()
		self.assertEqual(self.changed(), set())  # payroll is based on leave, attendance does not count
		frappe.db.set_single_value("Payroll Settings", "payroll_based_on", "Attendance")
		frappe.db.commit()
		frappe.clear_cache()
		try:
			self.assertLessEqual({"absent_days", "payment_days", "net_pay"}, self.changed())
		finally:
			frappe.db.set_single_value("Payroll Settings", "payroll_based_on", "Leave")
			self.clear("Attendance")

	def clear(self, *doctypes):
		for doctype in doctypes:
			frappe.db.delete(doctype, {"employee": self.person})
		frappe.db.commit()
		frappe.clear_cache()

	def test_loan_repayment_and_new_loan(self):
		doc = frappe.get_doc({"doctype": "Loan Repayment", "against_loan": self.loan, "company": COMPANY, "applicant_type": "Employee",
			"applicant": self.person, "posting_date": nowdate(), "value_date": nowdate(), "amount_paid": 500, "repayment_type": "Normal Repayment"})
		doc.insert()
		doc.submit()
		frappe.db.commit()
		self.assertLessEqual({f"loans: {self.loan}", "total_loan_repayment", "net_pay"}, self.changed())
		second = fx.loan(self.person, 30000)
		self.assertIn(f"loans: {second}", self.changed())

	def test_another_overdue_day_changes_the_penalty(self):
		if getdate(add_days(nowdate(), 1)).month != getdate(nowdate()).month:
			self.skipTest("tomorrow is another payroll period")
		with fx.today_is(add_days(nowdate(), 1)):
			self.assertIn(f"loans: {self.loan}", self.changed())

	def test_review_snapshot_changes_with_the_amounts(self):
		old = self.preview()["payroll"]["calculation_snapshot"]
		self.assertEqual(old, self.preview()["payroll"]["calculation_snapshot"])
		frappe.db.sql("update `tabSalary Slip` set net_pay = net_pay - 1 where payroll_entry = %s", self.entry)
		self.assertNotEqual(old, self.preview()["payroll"]["calculation_snapshot"])


class TestBackgroundJob(PayrollCase):
	def setUp(self):
		super().setUp()
		frappe.cache.delete_value(jobs._key(COMPANY))
		self.addCleanup(frappe.cache.delete_value, jobs._key(COMPANY))
		self.people = [fx.employee(f"P{i}") for i in range(3)]
		frappe.db.commit()
		self.queue = []
		for patch in (mock.patch.object(jobs, "_WEB_SECONDS", 0), mock.patch.object(jobs.frappe, "enqueue", lambda method, **kw: self.queue.append(kw) if method == "st_automation.payroll.jobs.run" else None),
				mock.patch.object(jobs, "is_job_enqueued", lambda job_id: self.alive)):
			patch.start()
			self.addCleanup(patch.stop)
		self.alive = True

	def start(self):
		return self.generate()["job"]

	def work(self, user="hr"):
		"""What the RQ worker does."""
		kw = self.queue.pop()
		with as_user(user):
			jobs.run(kw["job"], kw["request"])
		return jobs.state(COMPANY)

	def slips(self):
		return frappe.db.count("Salary Slip", {"company": COMPANY})

	def test_queued_then_done(self):
		with as_user("hr"):
			job = self.start()
		self.assertEqual((job["status"], self.slips()), ("queued", 0))
		self.assertEqual(self.preview()["job"]["status"], "queued")  # a refreshed page finds it
		done = self.work()
		self.assertEqual((done["status"], done["done"], done["total"], self.slips()), ("done", 3, 3, 3))
		r = api.get_payroll_progress(COMPANY)["data"]
		self.assertEqual((r["result"]["created"], r["result"]["draft_count"], r["result"]["failed"]), (3, 3, []))

	def test_small_runs_stay_in_the_request(self):
		with mock.patch.object(jobs, "_WEB_SECONDS", 20):
			self.assertEqual(self.generate()["created"], 3)
		self.assertEqual(self.queue, [])

	def test_second_request_is_refused_while_one_is_active(self):
		self.start()
		self.assertIn("already being processed", self.generate(ok=False))
		self.assertEqual(len(self.queue), 1)
		self.assertNotIn("job", {k for k, v in self.preview(company=OTHER).items() if k == "job" and v})

	def test_access_is_checked_again_in_the_worker(self):
		self.addCleanup(fx.restore_access)
		for change in (
			lambda: self.allow("hr", "Company", OTHER),
			lambda: frappe.db.set_value("User", "stpt_hr@example.com", "enabled", 0),
			lambda: fx.set_roles("hr", "Accounts Manager"),
		):
			with as_user("hr"):
				self.start()
			change()
			frappe.db.commit()
			frappe.clear_cache()
			state = self.work()
			frappe.db.delete("User Permission", {"user": "stpt_hr@example.com"})
			fx.restore_access()
			self.assertEqual((state["status"], self.slips()), ("failed", 0))
			self.assertTrue(state["error"])

	def test_changed_employees_make_the_job_fail_and_a_retry_works(self):
		self.start()
		fx.employee("Late addition")
		frappe.db.commit()
		state = self.work()
		self.assertEqual((state["status"], self.slips()), ("failed", 0))
		self.assertIn("confirm again", state["error"])
		self.start()
		self.assertEqual((self.work()["status"], self.slips()), ("done", 4))

	def test_error_and_timeout_save_nothing(self):
		from rq.timeouts import JobTimeoutException

		for error in (RuntimeError("fault"), JobTimeoutException("Task exceeded maximum timeout value")):
			real, calls = drafts._new_slip, []

			def broken(entry, employee):
				calls.append(employee)
				if len(calls) == 2:
					raise error
				return real(entry, employee)

			self.start()
			target = mock.patch.object(drafts, "_new_slip", broken) if isinstance(error, JobTimeoutException) else \
				mock.patch.object(drafts, "insert_slips", side_effect=error)
			with target:
				state = self.work()
			self.assertEqual((state["status"], state["outcome"], self.slips()), ("failed", None, 0))
			self.assertEqual(frappe.db.count("Payroll Entry", {"company": COMPANY}), 0)
			self.assertFalse(lock.is_locked(COMPANY) or extensions.in_service())

	def test_dead_worker_is_noticed_and_can_be_retried(self):
		job = self.start()
		jobs._save(job, status="running")
		with fx.today_is(nowdate()), mock.patch.object(jobs, "time_diff_in_seconds", return_value=31):
			state = jobs.state(COMPANY)  # nobody holds the lock
			self.assertEqual(state["status"], "failed")
			self.assertIn("stopped before it finished", state["error"])
			self.assertEqual(self.start()["status"], "queued")

	def test_unreachable_queue_is_reported(self):
		def offline(*args, **kwargs):
			raise ConnectionError("no redis")

		with mock.patch.object(jobs.frappe, "enqueue", offline):
			self.generate(ok=False)
		self.assertEqual(jobs.state(COMPANY)["status"], "failed")

	def test_progress_is_private_to_payroll_roles(self):
		self.start()
		with as_user("nobody"), self.assertRaises(frappe.PermissionError):
			api.get_payroll_progress(COMPANY)
