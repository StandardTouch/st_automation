"""Official submission on a disposable site, with real documents, ledger and loans.

`bench --site <disposable site> run-tests --module st_automation.tests.test_payroll_submission`
"""
import json
import time
from unittest import mock

import frappe
from frappe.utils import add_days, flt, getdate

from st_automation.api import payroll as api
from st_automation.payroll import drafts, jobs, payslips, preflight, submission
from st_automation.payroll.extensions import service
from st_automation.tests import payroll_fixtures as fx
from st_automation.tests.payroll_fixtures import COMPANY, OTHER, PayrollCase, as_user, today_is

setUpModule = fx.set_up_module


def gl(account, **filters):
	conditions = {"account": account, "is_cancelled": 0, **filters}
	return flt(sum(flt(r.debit) - flt(r.credit) for r in frappe.get_all("GL Entry", filters=conditions, fields=["debit", "credit"])), 2)


def facts(entry=None):
	"""Everything a failed submission must leave as it was."""
	out = fx.fingerprint()
	for doctype in ("Salary Slip", "Salary Slip Loan", "Salary Detail", "Payroll Entry", "Payroll Exclusion", "Loan Repayment Detail", "Journal Entry Account"):
		columns = ", ".join(f"`{c}`" for c in frappe.db.get_table_columns(doctype))
		out[doctype] = frappe.db.sql(f"select count(*), sum(crc32(concat_ws('|', {columns}))) from `tab{doctype}`")[0]
	return out


class SubmissionCase(PayrollCase):
	def setUp(self):
		super().setUp()
		self.period = fx.month(-1)  # a month that is over: attendance and demands do not move
		self.payable = frappe.db.get_value("Company", COMPANY, "default_payroll_payable_account")

	def seen(self, entry, can_submit=None):
		r = api.get_payroll_confirmation(entry)
		self.assertEqual(r["status"], "success", r["message"])
		if can_submit is not None:
			self.assertEqual(r["data"]["can_submit"], can_submit, (r["data"]["blockers"], r["data"]["changes"]))
		return r["data"]

	def codes(self, entry):
		return {b["code"] for b in self.seen(entry)["blockers"]}

	def submit(self, entry, ok=True, snapshot=None):
		r = api.submit_payroll(entry, snapshot or self.seen(entry)["snapshot"], 1)
		self.assertEqual(r["status"], "success" if ok else "error", r["message"])
		return r["data"]["submission"] if ok else r["message"]

	def slips(self, entry, docstatus=1):
		return frappe.get_all("Salary Slip", {"payroll_entry": entry, "docstatus": docstatus}, "*", order_by="employee_name")

	def settings(self, **values):
		old = {k: frappe.db.get_single_value("Payroll Settings", k) for k in values}

		def put(v):
			frappe.db.set_single_value("Payroll Settings", v)
			frappe.db.commit()
			frappe.clear_cache()

		put(values)
		self.addCleanup(put, old)

	def additional(self, employee, component, amount):
		doc = frappe.get_doc({"doctype": "Additional Salary", "employee": employee, "company": COMPANY, "salary_component": component, "amount": amount,
			"payroll_date": self.period[1], "currency": "INR", "overwrite_salary_structure_amount": 0}).insert()
		doc.submit()
		frappe.db.commit()
		return doc.name

	def pay(self, entry, withheld=False):
		"""The native bank entry of HRMS, submitted."""
		frappe.db.set_value("Payroll Entry", entry, "payment_account", fx.account(COMPANY, fx.ABBR, "STPT Bank", "Bank Accounts", "Asset", "Bank"))
		frappe.get_doc("Payroll Entry", entry).make_bank_entry(withheld)
		payment = frappe.get_doc("Journal Entry", {"company": COMPANY, "docstatus": 0, "voucher_type": "Bank Entry"})
		payment.update({"cheque_no": "1", "cheque_date": self.period[1]})
		payment.save()
		payment.submit()
		frappe.db.commit()
		return payment

	def exclude(self, *employees, reason="Loan repayment issue"):
		r = api.exclude_employees(COMPANY, *self.period, json.dumps(employees), reason, None, self.preview()["snapshot"])
		self.assertEqual(r["status"], "success", r["message"])
		return r["data"]

	def seven(self):
		"""Six positive salaries and one held because of a loan far beyond the salary."""
		self.six = [fx.employee(f"Paid {i}", base) for i, base in enumerate((50000, 42000, 36500, 31000, 26250, 22255.79))]
		self.imran = fx.employee("Imran", 50100)
		self.big = fx.loan(self.imran, amount=22000000, periods=1, first_due=self.period[1])
		return self.generate()["payroll_entry"]


class TestSevenEmployees(SubmissionCase):
	def test_the_complete_scenario(self):
		entry = self.seven()
		held = self.seen(entry, can_submit=False)
		self.assertEqual([b["code"] for b in held["blockers"]], ["held"])
		self.assertIn("held", self.submit(entry, ok=False))
		loan_before = frappe.db.get_value("Loan", self.big, ["total_principal_paid", "status", "modified"])
		self.exclude(self.imran)

		p = self.preview()
		self.assertEqual((p["review"]["counts"]["ready"], p["review"]["counts"]["excluded"]), (6, 1))
		self.assertTrue(p["payroll"]["submission"]["allowed"])
		self.assertEqual(p["payroll"]["submission"]["employees"], 6)
		seen = self.seen(entry, can_submit=True)
		net = sum(s.net_pay for s in self.slips(entry, 0))
		self.assertEqual((seen["totals"]["employee_count"], seen["counts"]["excluded"]), (6, 1))
		self.assertAlmostEqual(seen["totals"]["net_pay"], net, 2)
		self.assertEqual(seen["accounting"]["debit"], seen["accounting"]["credit"])
		self.assertEqual(frappe.db.count("Journal Entry", {"company": COMPANY}), frappe.db.count("Journal Entry", {"company": COMPANY, "docstatus": 1}))
		record = frappe.get_doc("Payroll Submission", self.submit(entry))

		slips = self.slips(entry)
		self.assertEqual({s.employee for s in slips}, set(self.six))
		self.assertTrue(all(s.journal_entry for s in slips))
		self.assertEqual(gl(self.payable), -flt(net, 2))
		self.assertEqual((record.status, record.submitted_count, record.excluded_count, record.confirmed_by), ("Completed", 6, 1, "Administrator"))
		self.assertEqual(sorted(d.document_name for d in record.documents if d.document_type == "Salary Slip"), sorted(s.name for s in slips))
		self.assertEqual(frappe.db.get_value("Loan", self.big, ["total_principal_paid", "status", "modified"]), loan_before)
		self.assertFalse(frappe.db.exists("Loan Repayment", {"against_loan": self.big}))
		p = self.preview()
		self.assertEqual((p["payroll"]["status"], p["payroll"]["status_label"]), ("payroll_completed", "Submitted and accounted, payment pending"))
		self.assertEqual([x["employee"] for x in p["review"]["pending"]], [self.imran])

		# The loan is corrected in Lending. A supplementary payroll then pays Imran alone.
		frappe.db.set_value("Loan", self.big, "repay_from_salary", 0)
		frappe.db.commit()
		original = [(s.name, str(s.modified)) for s in slips]
		extra = self.generate(employees=json.dumps([self.imran]))["payroll_entry"]
		self.assertEqual(self.seen(extra, True)["run_type"], "Supplementary")
		done = self.submit(extra)
		self.assertEqual([(s.name, str(s.modified)) for s in self.slips(entry)], original)
		self.assertEqual([s.employee for s in self.slips(extra)], [self.imran])
		x = frappe.get_all("Payroll Exclusion", {"employee": self.imran}, "*")[0]
		self.assertEqual((x.status, x.supplementary_entry, x.supplementary_slip, x.submission, x.resolved_by), ("Resolved", extra, self.slips(extra)[0].name, done, "Administrator"))
		self.assertTrue(x.resolved_on)
		self.assertEqual(gl(self.payable), -flt(net + self.slips(extra)[0].net_pay, 2))
		p = self.preview()
		self.assertEqual((p["review"]["pending"], p["review"]["counts"]["submitted"]), ([], 7))
		self.assertIn("Paid through supplementary payroll", [e["event"] for e in api.get_exclusion_history(COMPANY, *self.period, self.imran)["data"]])

		# Submitting either run again answers with the finished one.
		before = facts()
		for name in (entry, extra):
			again = api.submit_payroll(name, "whatever", 1)
			self.assertEqual((again["status"], again["data"]["repeated"]), ("success", True))
		self.assertEqual(facts(), before)


class TestPreflight(SubmissionCase):
	def test_simple_run(self):
		fx.employee("A", 50000)
		entry = self.generate()["payroll_entry"]
		before = facts()
		seen = self.seen(entry, True)
		self.assertEqual(facts(), before)
		# The fixture books the PF deduction to the same account as the salary.
		self.assertEqual([(x["root_type"], x["debit"], x["credit"]) for x in seen["accounting"]["accrual"]], [("Expense", 50000, 500), ("Liability", 0, 49500)])
		self.assertIsNone(seen["totals"]["rounded_payable"])

	def test_needs_the_checkbox_and_the_current_snapshot(self):
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		self.assertIn("Confirm that", api.submit_payroll(entry, self.seen(entry)["snapshot"])["message"])
		self.assertIn("changed since you reviewed", self.submit(entry, ok=False, snapshot="old"))
		self.assertEqual(self.slips(entry), [])

	def test_future_month(self):
		self.period = fx.month(1)
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		self.assertIn("future", self.codes(entry))
		self.assertIn("has not started", self.submit(entry, ok=False))

	def test_failed_employee_blocks_and_missing_structure_does_not(self):
		fx.employee("A")
		fx.employee("No structure", base=0)
		entry = self.generate()["payroll_entry"]
		self.assertEqual(self.seen(entry, True)["counts"]["missing_structure"], 1)
		frappe.db.set_value("Payroll Entry", entry, "st_failed", json.dumps([{"employee": fx.employee("Broken"), "error": "no way."}]))
		frappe.db.commit()
		self.assertEqual(self.codes(entry), {"failed"})

	def test_missing_accounts(self):
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		row = frappe.db.get_value("Salary Component Account", {"parent": "STPT PF", "company": COMPANY}, ["name", "account"], as_dict=True)
		self.addCleanup(lambda: (frappe.db.set_value("Salary Component Account", row.name, "account", row.account), frappe.db.commit()))
		frappe.db.set_value("Salary Component Account", row.name, "account", None)
		frappe.db.commit()
		found = self.seen(entry, False)["blockers"]
		self.assertEqual([(b["code"], b["document_name"]) for b in found], [("account", "STPT PF")])
		self.assertIn("STPT PF", self.submit(entry, ok=False))

	def test_bad_payable_and_cost_center(self):
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		stock = frappe.db.get_value("Account", {"company": COMPANY, "is_group": 1, "root_type": "Liability"})
		frappe.db.set_value("Payroll Entry", entry, {"payroll_payable_account": stock, "cost_center": None})
		frappe.db.commit()
		self.assertEqual(self.codes(entry), {"account", "cost_center"})

	def test_closed_accounting_period_and_frozen_date(self):
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		field = "accounts_frozen_till_date" if frappe.get_meta("Company").has_field("accounts_frozen_till_date") else None
		target = ("Company", COMPANY, field) if field else ("Accounts Settings", "Accounts Settings", "acc_frozen_upto")
		frappe.db.set_value(*target, self.period[1])
		frappe.db.commit()
		self.addCleanup(lambda: (frappe.db.set_value(*target, None), frappe.db.commit(), frappe.clear_cache()))
		frappe.clear_cache()
		with as_user("hr"):
			self.assertEqual([b["code"] for b in self.seen(entry, False)["blockers"]], ["accounting"])
			self.assertIn("before", self.submit(entry, ok=False))
		self.assertEqual(self.slips(entry), [])
		frappe.db.set_value(*target, None)
		frappe.clear_cache()
		closed = frappe.get_doc({"doctype": "Accounting Period", "period_name": "STPT closed", "company": COMPANY, "start_date": self.period[0], "end_date": self.period[1],
			"closed_documents": [{"document_type": "Journal Entry", "closed": 1}]}).insert()
		frappe.db.commit()
		self.addCleanup(lambda: (frappe.delete_doc("Accounting Period", closed.name, force=1), frappe.db.commit(), frappe.clear_cache()))
		self.assertIn("accounting", self.codes(entry))

	def test_changed_salary_shows_both_amounts(self):
		a = fx.employee("A", 50000)
		entry = self.generate()["payroll_entry"]
		snapshot = self.seen(entry, True)["snapshot"]
		api.quick_add_incentive(a, 1000, "STPT Bonus", self.period[1])
		seen = self.seen(entry, False)
		self.assertEqual([(c["before"], c["now"], c["difference"]) for c in seen["changes"]], [(49500, 50500, 1000)])
		self.assertIn("incentive", seen["changes"][0]["reason"])
		before = facts()
		self.assertIn("changed since the review", self.submit(entry, ok=False, snapshot=snapshot))
		self.assertEqual(facts(), before)
		last = self.preview()["submissions"][0]
		self.assertEqual((last["status"], last["changes"][0]["difference"]), ("Failed", 1000))
		self.assertEqual(self.preview()["payroll"]["status_label"], "Submission failed")
		api.recalculate_employee(COMPANY, *self.period, a, self.preview()["snapshot"])
		record = frappe.get_doc("Payroll Submission", self.submit(entry))
		self.assertEqual((record.net_pay, record.retry_of), (50500, last["name"]))

	def test_duplicate_slip_and_partly_submitted_run(self):
		a = fx.employee("A")
		b = fx.employee("B")
		entry = self.generate()["payroll_entry"]
		own = frappe.db.get_value("Salary Slip", {"employee": a, "docstatus": 0})
		doc = frappe.get_doc("Salary Slip", own)
		copy = frappe.copy_doc(doc)
		copy.update({"payroll_entry": None, "name": "STPT-DUP"})
		copy.db_insert()
		frappe.db.commit()
		self.assertIn("duplicate", self.codes(entry))
		frappe.db.delete("Salary Slip", {"name": copy.name})
		frappe.db.set_value("Salary Slip", {"employee": b, "docstatus": 0}, "docstatus", 1)
		frappe.db.commit()
		self.assertIn("partly_submitted", self.codes(entry))
		self.assertFalse(self.preview()["payroll"]["submission"]["allowed"])

	def test_native_run_is_not_submitted_here(self):
		entry, _ = self.legacy_entry([fx.employee("A")])
		self.assertEqual(self.codes(entry.name), {"not_managed"})
		before = facts()
		self.assertIn("not prepared in HR Operations", self.submit(entry.name, ok=False))
		self.assertEqual(facts(), before)

	def test_zero_net_pay_is_submitted(self):
		a = fx.employee("A", 10000)
		self.additional(a, "STPT Fine", 9900)
		entry = self.generate()["payroll_entry"]
		self.submit(entry)
		self.assertEqual((self.slips(entry)[0].net_pay, gl(self.payable)), (0, 0))


class TestSubmission(SubmissionCase):
	def test_only_this_run_and_company(self):
		fx.employee("A")
		other = fx.employee("Elsewhere", company=OTHER)
		there = self.generate(company=OTHER)["payroll_entry"]
		entry = self.generate()["payroll_entry"]
		self.submit(entry)
		self.assertEqual(frappe.db.get_value("Salary Slip", {"employee": other}, "docstatus"), 0)
		self.assertEqual(len(self.slips(there, 0)), 1)

	def test_year_to_date_and_additional_salary(self):
		a = fx.employee("A", 40000)
		first, last = fx.month(-2), self.period
		self.period = first
		self.submit(self.generate()["payroll_entry"])
		self.period = last
		api.quick_add_incentive(a, 1500, "STPT Bonus", last[1])
		entry = self.generate()["payroll_entry"]
		self.submit(entry)
		slip = self.slips(entry)[0]
		same_year = getdate(first[0]).year - (getdate(first[0]).month < 4) == getdate(last[0]).year - (getdate(last[0]).month < 4)
		self.assertEqual((slip.net_pay, slip.year_to_date), (41100, 80700 if same_year else 41100))
		self.assertEqual(slip.month_to_date, slip.net_pay)

	def test_two_requests_at_once(self):
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		snapshot = self.seen(entry)["snapshot"]
		seen = []
		original = submission._submit

		def second(slips, progress):
			seen.append(self.elsewhere("api.submit_payroll", entry, snapshot, 1))
			return original(slips, progress)

		with mock.patch.object(submission, "_submit", second):
			self.submit(entry, snapshot=snapshot)
		self.assertIn("already being processed", seen[0])
		self.assertEqual((len(self.slips(entry)), frappe.db.count("Payroll Submission", {"payroll_entry": entry})), (1, 1))

	def elsewhere(self, function, *args):
		"""Call the API on another database connection, as a second browser tab does."""
		import subprocess
		import sys

		code = (f"import frappe; frappe.init({frappe.local.site!r}, sites_path={frappe.local.sites_path!r}); frappe.connect(); frappe.set_user('Administrator')\n"
			f"from st_automation.api import payroll as api\nr = {function}(*{args!r}); print('ANSWER', r['status'], r['message'])")
		out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
		return next((x for x in out.stdout.splitlines() if x.startswith("ANSWER")), out.stderr[-500:])

	def test_record_is_read_only_and_unique(self):
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		record = frappe.get_doc("Payroll Submission", self.submit(entry))
		record.status = "Failed"
		with self.assertRaises(frappe.ValidationError):
			record.save()
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc("Payroll Submission", record.name)
		with service(), self.assertRaises(frappe.UniqueValidationError):
			frappe.get_doc({"doctype": "Payroll Submission", "company": COMPANY, "payroll_entry": entry, "status": "Queued"}).insert()

	def test_undone_documents_send_nothing(self):
		"""Webhooks and browser updates of a calculation are dropped, those of the real document are kept."""
		frappe.local._webhook_queue = ["real"]
		try:
			for nested in (True, False):
				with drafts.undone(nested):
					self.assertFalse(getattr(frappe.local, "_webhook_queue", None))
					frappe.local._webhook_queue = ["phantom"]
				self.assertEqual(frappe.local._webhook_queue, ["real"])
		finally:
			del frappe.local._webhook_queue

	def test_native_actions_stay_closed(self):
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		slip = self.slips(entry, 0)[0].name
		with as_user("hr"):
			for action in (lambda: frappe.get_doc("Salary Slip", slip).submit(), lambda: frappe.get_doc("Payroll Entry", entry).submit_salary_slips()):
				with self.assertRaises((frappe.ValidationError, frappe.PermissionError)):
					action()
				frappe.db.rollback()
		self.submit(entry)
		with as_user("hr"), self.assertRaises((frappe.ValidationError, frappe.PermissionError)):
			frappe.get_doc("Salary Slip", slip).cancel()


class TestRoles(SubmissionCase):
	def test_who_may_submit(self):
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		snapshot = self.seen(entry)["snapshot"]
		for user in ("hr_user", "payroll", "accounts", "nobody"):
			with as_user(user):
				for call in (lambda: api.submit_payroll(entry, snapshot, 1), lambda: api.get_payroll_confirmation(entry), lambda: api.retry_payslip_emails("x")):
					with self.assertRaises(frappe.PermissionError):
						call()
		for user in ("hr_user", "payroll", "accounts"):
			with as_user(user):
				self.assertFalse(self.preview()["payroll"]["submission"]["allowed"])
		with as_user("hr"):
			name = self.submit(entry)
		self.assertEqual(frappe.db.get_value("Payroll Submission", name, "confirmed_by"), "stpt_hr@example.com")
		self.assertEqual(frappe.db.get_value("Salary Slip", {"payroll_entry": entry}, "modified_by"), "stpt_hr@example.com")
		with as_user("accounts"):
			self.assertTrue(api.get_payroll_submission(name)["data"]["ledger"])
		with as_user("hr_user"):
			seen = api.get_payroll_submission(name)["data"]
			self.assertEqual((seen["ledger"], list(seen["documents"])), ([], ["Salary Slip"]))

	def test_system_manager(self):
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		with as_user("system"):
			self.submit(entry)

	def test_company_and_employee_limits(self):
		a = fx.employee("A")
		fx.employee("B")
		entry = self.generate()["payroll_entry"]
		for limit in (("Company", OTHER, None), ("Employee", a, None), ("Company", OTHER, "Journal Entry")):
			self.allow("hr", *limit)
			with as_user("hr"), self.assertRaises(frappe.PermissionError):
				api.submit_payroll(entry, "x", 1)
			frappe.db.delete("User Permission", {"user": "stpt_hr@example.com"})
			frappe.db.commit()
			frappe.clear_cache()
		self.assertEqual(self.slips(entry), [])

	def test_role_taken_away_while_the_job_waits(self):
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		self.addCleanup(fx.restore_access)
		for change in (lambda: fx.set_roles("hr", "HR User"), lambda: (fx.restore_access(), frappe.db.set_value("User", "stpt_hr@example.com", "enabled", 0), frappe.db.commit())):
			fx.restore_access()
			queued = []
			with as_user("hr"), mock.patch.object(jobs, "needed", return_value=True), mock.patch.object(frappe, "enqueue", lambda *a, **k: queued.append(k)), \
					mock.patch.object(jobs, "is_job_enqueued", return_value=True):
				self.submit(entry)
			change()
			before = facts()
			with as_user("hr"):
				jobs.run(queued[0]["job"], queued[0]["request"])
			self.assertEqual(facts(), before)
			self.assertEqual(self.preview()["submissions"][0]["status"], "Failed")


class TestBackground(SubmissionCase):
	def setUp(self):
		super().setUp()
		frappe.cache.delete_value(jobs._key(COMPANY))
		fx.employee("A")
		self.entry = self.generate()["payroll_entry"]
		self.queued = []
		for p in (mock.patch.object(jobs, "needed", return_value=True), mock.patch.object(frappe, "enqueue", lambda *a, **k: self.queued.append(k)),
				mock.patch.object(jobs, "is_job_enqueued", return_value=True), mock.patch.object(jobs, "get_job", return_value=None)):
			p.start()
			self.addCleanup(p.stop)
		self.addCleanup(lambda: frappe.cache.delete_value(jobs._key(COMPANY)))

	def test_runs_and_reports_stages(self):
		record = self.submit(self.entry)
		self.assertEqual(self.preview()["submissions"][0]["status"], "Queued")
		self.assertIn("already being processed", self.submit(self.entry, ok=False))
		stages = []
		with mock.patch.object(jobs, "_save", side_effect=lambda job, **v: stages.append(v.get("stage")) or job):
			jobs.run(self.queued[0]["job"], {})
		for stage in ("Validating payroll", "Checking salary changes", "Submitting salary slips", "Creating salary accrual accounting", "Verifying financial records", "Completing payroll", "Finished"):
			self.assertIn(stage, stages)
		self.assertEqual(frappe.db.get_value("Payroll Submission", record, "status"), "Completed")
		before = facts()
		jobs.run(self.queued[0]["job"], {})  # the queue may deliver a job twice
		self.assertEqual(facts(), before)
		self.assertEqual(frappe.db.count("Journal Entry", {"company": COMPANY}), 1)

	def test_cancel_only_while_waiting(self):
		record = self.submit(self.entry)
		with as_user("payroll"), self.assertRaises(frappe.PermissionError):
			api.cancel_payroll_job(COMPANY)
		self.assertEqual(api.cancel_payroll_job(COMPANY)["status"], "success")
		self.assertEqual(frappe.db.get_value("Payroll Submission", record, "status"), "Cancelled")
		jobs.run(self.queued[0]["job"], {})
		self.assertEqual(self.slips(self.entry), [])
		self.submit(self.entry)

	def test_dead_worker_is_recognised_and_can_be_repeated(self):
		record = self.submit(self.entry)
		with service():
			doc = frappe.get_doc("Payroll Submission", record)
			doc.status = "Processing"
			doc.save()
		frappe.db.commit()
		frappe.cache.delete_value(jobs._key(COMPANY))
		self.assertEqual(self.preview()["submissions"][0]["status"], "Failed")
		with mock.patch.object(jobs, "needed", return_value=False):
			again = self.submit(self.entry)
		self.assertEqual(frappe.get_all("Payroll Submission", {"payroll_entry": self.entry}, ["name", "status"], order_by="name", as_list=True), ((record, "Failed"), (again, "Completed")))
		self.assertEqual(frappe.db.get_value("Payroll Submission", again, "retry_of"), record)


class TestCalculation(SubmissionCase):
	"""What HRMS calculates is what is submitted and booked."""

	def booked(self, entry):
		self.submit(entry)
		slips = {s.employee: s for s in self.slips(entry)}
		self.assertAlmostEqual(gl(self.payable), -sum(s.net_pay for s in slips.values()), 1)
		return slips

	def test_everyone_excluded(self):
		a, b = fx.employee("A"), fx.employee("B")
		entry = self.generate()["payroll_entry"]
		self.exclude(a, b)
		self.assertFalse(self.preview()["payroll"]["submission"]["allowed"])
		self.assertIn("no_drafts", self.codes(entry))
		self.assertIn("no draft salary slips", self.submit(entry, ok=False))
		self.assertEqual(gl(self.payable), 0)

	def test_joiner_leaver_and_absence(self):
		start, end = self.period
		days = (getdate(end) - getdate(start)).days + 1
		joiner, leaver, absent = fx.employee("Joiner", date_of_joining=add_days(start, 9)), fx.employee("Leaver"), fx.employee("Absent")
		frappe.db.set_value("Employee", leaver, {"status": "Left", "relieving_date": add_days(start, 14)})
		self.settings(payroll_based_on="Attendance")
		leave_type = fx._once("Leave Type", "STPT Unpaid", leave_type_name="STPT Unpaid", is_lwp=1)
		self.addCleanup(lambda: (frappe.db.delete("Attendance", {"employee": absent}), frappe.db.commit()))
		for offset, values in ((2, {"status": "Absent"}), (3, {"status": "On Leave", "leave_type": leave_type})):
			doc = frappe.get_doc({"doctype": "Attendance", "employee": absent, "company": COMPANY, "attendance_date": add_days(start, offset), **values})
			doc.flags.ignore_validate = True
			doc.insert().submit()
		frappe.db.commit()
		slips = self.booked(self.generate()["payroll_entry"])
		self.assertEqual({e: slips[e].payment_days for e in slips}, {joiner: days - 9, leaver: 15, absent: days - 2})
		self.assertEqual((slips[absent].absent_days, slips[absent].leave_without_pay), (1, 1))
		for s in slips.values():
			self.assertAlmostEqual(s.gross_pay, 50000 * s.payment_days / days, 0)

	def test_attendance_changed_after_the_confirmation(self):
		a = fx.employee("A")
		self.settings(payroll_based_on="Attendance")
		entry = self.generate()["payroll_entry"]
		snapshot = self.seen(entry, True)["snapshot"]
		self.addCleanup(lambda: (frappe.db.delete("Attendance", {"employee": a}), frappe.db.commit()))
		frappe.get_doc({"doctype": "Attendance", "employee": a, "company": COMPANY, "attendance_date": self.period[0], "status": "Absent"}).insert().submit()
		frappe.db.commit()
		before = facts()
		self.assertIn("changed since the review", self.submit(entry, ok=False, snapshot=snapshot))
		self.assertEqual(facts(), before)
		self.assertIn("attendance", self.preview()["submissions"][0]["changes"][0]["reason"])

	def test_withheld_salary(self):
		a, b = fx.employee("A"), fx.employee("B", 30000)
		hold = frappe.get_doc({"doctype": "Salary Withholding", "employee": a, "company": COMPANY, "posting_date": self.period[1], "from_date": self.period[0],
			"payroll_frequency": "Monthly", "number_of_withholding_cycles": 1, "reason_for_withholding_salary": "Test"}).insert()
		hold.submit()
		frappe.db.commit()
		self.addCleanup(lambda: (frappe.db.delete("Salary Withholding Cycle", {"parent": hold.name}), frappe.db.delete("Salary Withholding", {"name": hold.name}), frappe.db.commit()))
		entry = self.generate()["payroll_entry"]
		self.assertEqual({e["employee"]: e["withheld"] for e in self.seen(entry, True)["employees"]}, {a: True, b: False})
		slips = self.booked(entry)
		self.assertEqual((slips[a].status, slips[b].status), ("Withheld", "Submitted"))
		self.assertAlmostEqual(self.pay(entry).total_debit, slips[b].net_pay, 0)
		self.assertAlmostEqual(gl(self.payable), -slips[a].net_pay, 1)
		self.assertNotEqual(self.preview()["payroll"]["status"], "payment_completed")

	def test_cents_and_rounding(self):
		for i, base in enumerate((33333.33, 27777.77, 19999.99)):
			fx.employee(f"E{i}", base)
		entry = self.generate()["payroll_entry"]
		totals = self.seen(entry, True)["totals"]
		slips = self.booked(entry)
		self.assertEqual(totals["net_pay"], flt(sum(s.net_pay for s in slips.values()), 2))
		self.assertEqual(totals["gross_pay"], 81111.09)

	def test_account_of_another_company(self):
		fx.employee("A")
		entry = self.generate()["payroll_entry"]
		own = frappe.db.get_value("Payroll Entry", entry, "payroll_payable_account")
		frappe.db.set_value("Payroll Entry", entry, "payroll_payable_account", frappe.db.get_value("Company", OTHER, "default_payroll_payable_account"))
		frappe.db.commit()
		self.assertIn("is not an account of", self.submit(entry, ok=False))
		self.assertEqual(self.slips(entry), [])
		frappe.db.set_value("Payroll Entry", entry, "payroll_payable_account", own)
		frappe.db.commit()
		self.booked(entry)


class TestLoans(SubmissionCase):
	def borrower(self, title="Borrower", base=50000, **loan):
		e = fx.employee(title, base)
		return e, fx.loan(e, **{"amount": 60000, "periods": 12, "first_due": self.period[1], **loan})

	def check(self, entry):
		"""Slip rows, Loan Repayments, demands and ledger say the same."""
		for s in self.slips(entry):
			for row in frappe.get_all("Salary Slip Loan", {"parent": s.name, "total_payment": [">", 0]}, "*"):
				r = frappe.get_doc("Loan Repayment", row.loan_repayment_entry)
				self.assertEqual((r.docstatus, r.against_loan, r.applicant), (1, row.loan, s.employee))
				self.assertAlmostEqual(r.amount_paid, row.total_payment, 2)
				self.assertAlmostEqual(r.principal_amount_paid, row.principal_amount, 2)
				self.assertAlmostEqual(r.total_interest_paid, row.interest_amount, 2)
				entries = frappe.get_all("GL Entry", {"voucher_no": r.name, "is_cancelled": 0}, ["debit", "credit"])
				self.assertAlmostEqual(sum(g.debit for g in entries), row.total_payment, 2)
				self.assertAlmostEqual(sum(g.credit for g in entries), row.total_payment, 2)
		self.assertAlmostEqual(gl(self.payable), -sum(s.net_pay for s in self.slips(entry)), 1)

	def test_one_loan(self):
		e, loan = self.borrower()
		entry = self.generate()["payroll_entry"]
		seen = self.seen(entry, True)
		self.assertAlmostEqual(seen["totals"]["loan_principal"] + seen["totals"]["loan_interest"] + seen["totals"]["loan_other"], seen["totals"]["loan_repayment"], 2)
		self.assertAlmostEqual(sum(x["credit"] for x in seen["accounting"]["loans"]), seen["totals"]["loan_repayment"], 2)
		owed = frappe.db.get_value("Loan", loan, "total_principal_paid")
		self.submit(entry)
		self.check(entry)
		paid = self.slips(entry)[0]
		self.assertAlmostEqual(frappe.db.get_value("Loan", loan, "total_principal_paid") - owed, paid.total_principal_amount, 2)
		self.assertEqual(frappe.db.count("Loan Repayment", {"against_loan": loan}), 1)
		self.assertFalse(frappe.db.exists("DocShare", {"share_doctype": "Loan"}))

	def test_as_hr_manager_without_loan_rights(self):
		e, loan = self.borrower()
		with as_user("hr"):
			self.assertFalse(frappe.has_permission("Loan Repayment", "create"))
			entry = self.generate()["payroll_entry"]
			self.submit(entry)
			self.assertFalse(frappe.has_permission("Loan", "read", loan))
		self.check(entry)
		self.assertEqual(frappe.db.get_value("Loan Repayment", {"against_loan": loan}, "owner"), "stpt_hr@example.com")

	def test_several_loans_of_several_employees(self):
		a, one = self.borrower("A")
		two = fx.loan(a, amount=24000, periods=6, first_due=self.period[1])
		b, three = self.borrower("B", 42000, rate=0)
		fx.employee("No loan")
		entry = self.generate()["payroll_entry"]
		self.submit(entry)
		self.check(entry)
		self.assertEqual({r.against_loan for r in frappe.get_all("Loan Repayment", {"company": COMPANY, "docstatus": 1}, "against_loan")}, {one, two, three})

	def test_overdue_instalment_with_penalty(self):
		e, loan = self.borrower(first_due=fx.month(-2)[1])
		entry = self.generate()["payroll_entry"]
		self.submit(entry)
		self.check(entry)

	def test_penalty_type_missing_in_the_offset_order(self):
		self.borrower(first_due=fx.month(-2)[1])
		entry = self.generate()["payroll_entry"]
		order = frappe.db.get_value("Loan Product", fx.PRODUCT, "collection_offset_sequence_for_standard_asset")
		self.addCleanup(fx.set_offset_order, order)
		fx.set_offset_order(order, "EMI (Principal + Interest)", "Penalty", "Charges")
		blocker, = self.seen(entry, False)["blockers"]
		self.assertEqual((blocker["code"], blocker["document_name"]), ("offset_order", order))

	def test_overdue_days_are_updated_for_the_hr_manager(self):
		"""Lending does this in a worker after the commit, with the rights of the user who submitted."""
		from lending.loan_management.doctype.process_loan_classification.process_loan_classification import create_process_loan_classification

		e, loan = self.borrower()
		other = fx.loan(fx.employee("Other"), amount=1000, periods=2, first_due=self.period[1], posted=False)
		self.exclude(frappe.db.get_value("Loan", other, "applicant"))
		with as_user("hr"):
			self.submit(self.generate()["payroll_entry"])
			create_process_loan_classification(posting_date=self.period[1], loan_product=fx.PRODUCT, loan=loan)
			frappe.db.commit()
			self.assertFalse(frappe.has_permission("Loan", "write", loan))
			for args in ({"loan": other, "posting_date": self.period[1]}, {"loan": loan, "posting_date": self.period[0]}, {"posting_date": self.period[1]}):
				with self.assertRaises(frappe.PermissionError):
					create_process_loan_classification(loan_product=fx.PRODUCT, **args)
				frappe.db.rollback()
		self.assertFalse(frappe.db.exists("DocShare", {"share_doctype": "Loan"}))

	def test_client_cannot_reset_the_overdue_state(self):
		"""The right to update a repaid loan belongs to the job of Lending, not to requests of the user."""
		e, loan = self.borrower()
		entry = self.generate()["payroll_entry"]
		with as_user("hr"):
			self.submit(entry)
			process = lambda **more: frappe.get_doc({"doctype": "Process Loan Classification", "loan": loan, "posting_date": self.period[1], **more})  # noqa: E731
			self.assertTrue(process()._in_loan_scope("submit"))
			for more in ({"force_update_dpd_in_loan": 1}, {"is_backdated": 1}):
				self.assertRaises(frappe.PermissionError, process(**more).insert)
			frappe.local.request = frappe._dict(method="POST")
			try:
				self.assertRaises(frappe.PermissionError, process().insert)
			finally:
				del frappe.local.request

	def test_changed_accounts_need_a_new_confirmation(self):
		self.borrower(posted=False)  # nothing is booked to the old account yet
		entry = self.generate()["payroll_entry"]
		snapshot = self.seen(entry, True)["snapshot"]
		old = frappe.db.get_value("Loan Product", fx.PRODUCT, "penalty_receivable_account")
		self.addCleanup(lambda: (frappe.db.set_value("Loan Product", fx.PRODUCT, "penalty_receivable_account", old), frappe.db.commit(), frappe.clear_cache()))
		frappe.db.set_value("Loan Product", fx.PRODUCT, "penalty_receivable_account", frappe.db.get_value("Loan Product", fx.PRODUCT, "additional_interest_receivable"))
		frappe.db.commit()
		self.assertIn("changed since you reviewed", self.submit(entry, ok=False, snapshot=snapshot))

	def test_missing_penalty_account(self):
		self.borrower(first_due=fx.month(-2)[1])
		entry = self.generate()["payroll_entry"]
		both = self.seen(entry, True)["accounting"]["loans"]
		self.assertTrue([x for x in both if "penalty_receivable" in x["account"] and "additional_interest_receivable" in x["account"]], both)
		old = frappe.db.get_value("Loan Product", fx.PRODUCT, "additional_interest_receivable")
		self.addCleanup(lambda: (frappe.db.set_value("Loan Product", fx.PRODUCT, "additional_interest_receivable", old), frappe.db.commit(), frappe.clear_cache()))
		frappe.db.set_value("Loan Product", fx.PRODUCT, "additional_interest_receivable", None)
		frappe.db.commit()
		self.assertIn("The additional interest receivable account", " ".join(b["message"] for b in self.seen(entry, False)["blockers"]))

	def test_loans_are_locked_before_the_first_read(self):
		self.borrower()
		entry = self.generate()["payroll_entry"]
		cls, seen, read = type(frappe.local.db), [], self.seen(entry, True)["snapshot"]
		sql, rollback = cls.sql, cls.rollback

		def logged(db, query, *args, **kwargs):
			seen.append(" ".join(str(query).lower().split()))
			return sql(db, query, *args, **kwargs)

		def undo(db, *args, **kwargs):
			seen.append("rollback")
			return rollback(db, *args, **kwargs)

		with mock.patch.object(cls, "sql", logged), mock.patch.object(cls, "rollback", undo):
			self.submit(entry, snapshot=read)
		slips = next(i for i, q in enumerate(seen) if q.startswith("select name from `tabsalary slip`") and q.endswith("for update"))
		lock = [i for i, q in enumerate(seen) if i > slips and "from `tabloan`" in q and q.endswith("for update")][1]
		start = max(i for i, q in enumerate(seen[:slips]) if q == "rollback")
		self.assertEqual([q for q in seen[start + 1:lock] if q.startswith("select") and not q.endswith("for update")], [])

	def test_loan_window_shows_what_was_paid(self):
		e, loan = self.unbooked("B", 50000, periods=10)
		self.journal((frappe.db.get_value("Loan", loan, "loan_account"), 50000, loan), (fx.account(COMPANY, fx.ABBR, "STPT Opening", "Current Liabilities", "Liability"), -50000, None))
		seen = lambda: (lambda d: (d["outstanding_principal"], [r["is_paid"] for r in d["repayment_schedule"]]))(api.get_loan_details(loan)["data"])  # noqa: E731
		self.repay(loan, 1000)  # before Lending asks for the instalment: an extra payment
		self.assertEqual(seen(), (49000, [False] * 10))
		fx.post_loan(loan)
		self.repay(loan, 2000)  # a part of the instalment
		self.assertEqual(seen(), (47000, [False] * 10))
		self.submit(self.generate()["payroll_entry"])
		self.assertEqual(seen(), (44000, [True] + [False] * 9))

	def test_loan_list_shows_every_loan_and_the_oldest_unpaid_instalment(self):
		_e, loan = self.borrower(first_due=fx.month(-2)[1])
		dates = [getdate(r["payment_date"]) for r in api.get_loan_details(loan)["data"]["repayment_schedule"]]
		listed = lambda: {l["name"]: l["next_repayment_date"] for l in api.get_active_loans(COMPANY)["data"]}  # noqa: E731
		self.assertLess(dates[0], getdate())
		self.assertEqual(getdate(listed()[loan]), dates[0])  # overdue
		self.period = fx.month(-2)
		self.submit(self.generate()["payroll_entry"])
		self.assertEqual(getdate(listed()[loan]), dates[1])

		template = frappe.get_doc("Loan", loan)
		for _i in range(21):
			copy = frappe.copy_doc(template)
			copy.update({"status": "Sanctioned"})
			copy.insert()
			copy.submit()
		frappe.db.commit()
		self.assertEqual(len(listed()), 22)

	def test_new_loan_respects_the_maximum_of_the_product(self):
		who = fx.employee("Borrower")
		frappe.db.commit()
		product = frappe.db.get_value("Loan Product", {"company": COMPANY, "is_term_loan": 1})
		limit = frappe.db.get_value("Loan Product", product, "maximum_loan_amount")
		new = lambda amount: api.create_loan_and_disburse(who, amount, 10, loan_product=product, disburse=0)  # noqa: E731
		self.assertIn("The maximum of Loan Product", new(limit + 1)["message"])
		self.assertFalse(frappe.db.exists("Loan", {"applicant": who}))
		answer = new(limit)
		self.assertEqual(answer["status"], "success", answer["message"])

	def test_two_months_in_a_row(self):
		e, loan = self.borrower(first_due=fx.month(-2)[1])
		last = self.period
		for period in (fx.month(-2), last):
			self.period = period
			entry = self.generate()["payroll_entry"]
			self.submit(entry)
		self.assertEqual(frappe.db.count("Loan Repayment", {"against_loan": loan, "docstatus": 1}), 2)
		self.assertAlmostEqual(gl(self.payable), -sum(s.net_pay for s in frappe.get_all("Salary Slip", {"employee": e, "docstatus": 1}, "net_pay")), 1)

	def test_loan_is_closed_by_the_last_instalment(self):
		e, loan = self.borrower(amount=12000, periods=1)
		entry = self.generate()["payroll_entry"]
		self.submit(entry)
		self.assertEqual(frappe.db.get_value("Loan", loan, "status"), "Closed")
		self.assertAlmostEqual(gl(self.payable), -self.slips(entry)[0].net_pay, 1)

	def test_missing_offset_sequence(self):
		self.borrower()
		entry = self.generate()["payroll_entry"]
		field = "collection_offset_sequence_for_standard_asset"
		old = frappe.db.get_value("Company", COMPANY, field)

		def put(value):
			for d in (("Company", COMPANY), ("Loan Product", fx.PRODUCT)):
				frappe.db.set_value(*d, field, value)
			frappe.db.commit()
			frappe.clear_cache()

		self.addCleanup(put, old)
		put(None)
		found = self.seen(entry, False)["blockers"]
		self.assertEqual([(b["code"], b["document_name"]) for b in found], [("offset_sequence", fx.PRODUCT)])
		self.assertIn("Lending cannot book", self.submit(entry, ok=False))

	def test_loan_accounting_off(self):
		e, loan = self.borrower()
		plain = fx.employee("Without loan", 30000)
		entry = self.generate()["payroll_entry"]
		self.addCleanup(lambda: (frappe.db.set_value("Company", COMPANY, "enable_loan_accounting", 1), frappe.db.commit(), frappe.clear_cache()))
		frappe.db.set_value("Company", COMPANY, "enable_loan_accounting", 0)
		frappe.db.commit()
		frappe.clear_cache()
		blocker, = self.seen(entry, False)["blockers"]
		self.assertEqual((blocker["code"], blocker["employees"]), ("loan_accounting", [e]))
		self.assertAlmostEqual(blocker["amount"], frappe.db.get_value("Salary Slip", {"employee": e, "docstatus": 0}, "total_loan_repayment"), 2)
		self.assertIn("switched off", self.submit(entry, ok=False))
		self.exclude(e)
		self.submit(entry)  # runs without loans keep working
		self.assertEqual([s.employee for s in self.slips(entry)], [plain])
		self.assertEqual(frappe.db.get_value("Company", COMPANY, "enable_loan_accounting"), 0)

	def accounting(self, on):
		frappe.db.set_value("Company", COMPANY, "enable_loan_accounting", on)
		frappe.db.commit()
		frappe.clear_cache()

	def unbooked(self, title, amount, rate=0, **loan):
		"""A loan that was paid out while loan accounting was off."""
		self.addCleanup(self.accounting, 1)
		self.accounting(0)
		e = fx.employee(title)
		if not rate:
			frappe.db.set_value("Loan Product", fx.PRODUCT, "rate_of_interest", 0)
			frappe.clear_cache()
		try:
			name = fx.loan(e, amount, rate=rate, first_due=self.period[1], posted=False, **loan)
		finally:
			frappe.db.set_value("Loan Product", fx.PRODUCT, "rate_of_interest", 12)
			self.accounting(1)
		# Lending leaves the cost center of an interest-free loan empty, and then cannot book its penalties.
		frappe.db.set_value("Loan", name, "cost_center", frappe.db.get_value("Company", COMPANY, "cost_center"))
		frappe.db.commit()
		return e, name

	def journal(self, *lines):
		doc = frappe.get_doc({"doctype": "Journal Entry", "company": COMPANY, "posting_date": self.period[0], "voucher_type": "Opening Entry", "accounts": [
			{"account": a, "debit_in_account_currency": max(v, 0), "credit_in_account_currency": max(-v, 0), "is_advance": "No",
				**({"reference_type": "Loan", "reference_name": ref} if ref else {})} for a, v, ref in lines]}).insert()
		doc.submit()
		frappe.db.commit()

	def test_the_loan_of_another_employee_proves_nothing(self):
		"""A owes 100,000 in the ledger. B owes 50,000 that was never booked, in the same account."""
		a, booked = self.borrower("A", amount=100000)
		b, unbooked = self.unbooked("B", 50000, periods=10)
		entry = self.generate()["payroll_entry"]
		account = frappe.db.get_value("Loan", unbooked, "loan_account")
		self.assertEqual((account, gl(account)), (frappe.db.get_value("Loan", booked, "loan_account"), 100000))
		self.assertEqual(frappe.db.get_value("Salary Slip", {"employee": b, "docstatus": 0}, "total_loan_repayment"), 5000)
		found = self.seen(entry, False)["blockers"]
		self.assertEqual([(x["code"], x["document_name"], x["employee"]) for x in found], [("loan_ledger", unbooked, b)])
		self.assertIn("50,000.00 of principal outstanding", found[0]["message"])
		before = facts()
		self.assertIn("Finance has to review", self.submit(entry, ok=False))
		self.assertEqual(facts(), before)
		self.exclude(b)
		self.submit(entry)
		self.check(entry)
		# Finance approves an opening balance for this loan: a native Journal Entry, no disbursement needed.
		self.journal((account, 50000, unbooked), (fx.account(COMPANY, fx.ABBR, "STPT Opening", "Current Liabilities", "Liability"), -50000, None))
		extra = self.generate(employees=json.dumps([b]))["payroll_entry"]
		self.submit(extra)
		self.assertEqual((gl(account, against_voucher=unbooked), self.slips(extra)[0].net_pay), (45000, 44500))

	def test_opening_balance_that_names_no_loan(self):
		b, loan = self.unbooked("B", 50000, periods=10)
		account = frappe.db.get_value("Loan", loan, "loan_account")
		self.journal((account, 80000, None), (fx.account(COMPANY, fx.ABBR, "STPT Opening", "Current Liabilities", "Liability"), -80000, None))
		entry = self.generate()["payroll_entry"]
		found, = self.seen(entry, False)["blockers"]
		self.assertIn("80,000.00 that names no loan", found["message"])
		self.journal((account, 50000, loan), (account, -50000, None))  # Finance says which part belongs to this loan
		self.assertEqual(gl(account), 80000)
		self.submit(entry)
		self.assertEqual((gl(account), gl(account, against_voucher=loan)), (75000, 45000))

	def test_repaid_while_accounting_was_off(self):
		"""The ledger still shows money that was already paid back."""
		e, loan = self.borrower()
		self.addCleanup(self.accounting, 1)
		self.accounting(0)
		self.repay(loan, 1000)
		self.accounting(1)
		self.assertEqual({x["code"] for x in self.seen(self.generate()["payroll_entry"])["blockers"]}, {"loan_ledger"})

	def test_final_check_compares_every_loan_with_the_ledger(self):
		self.borrower()
		entry = self.generate()["payroll_entry"]
		snapshot, before, original = self.seen(entry, True)["snapshot"], facts(), submission._accrue

		def moved(name, slips):
			frappe.db.sql("update `tabGL Entry` set against_voucher = null where voucher_type = 'Loan Disbursement' and company = %s", COMPANY)
			return original(name, slips)

		with mock.patch.object(submission, "_accrue", moved):
			self.assertIn("but Lending shows", self.submit(entry, ok=False, snapshot=snapshot))
		self.assertEqual(facts(), before)

	def test_later_repayment_blocks(self):
		e, loan = self.borrower()
		entry = self.generate()["payroll_entry"]
		r = frappe.get_doc({"doctype": "Loan Repayment", "against_loan": loan, "value_date": add_days(self.period[1], 1), "posting_date": add_days(self.period[1], 1),
			"amount_paid": 1000, "company": COMPANY}).insert()
		r.submit()
		frappe.db.commit()
		self.assertIn("later_repayment", self.codes(entry))

	def test_earlier_slip_that_never_repaid(self):
		e, loan = self.borrower(first_due=fx.month(-2)[1])
		period, self.period = self.period, fx.month(-2)
		old = self.generate()["payroll_entry"]
		frappe.db.set_value("Salary Slip", {"payroll_entry": old}, "docstatus", 1)
		frappe.db.commit()
		self.period = period
		entry = self.generate()["payroll_entry"]
		self.assertIn("legacy_repayment", self.codes(entry))

	def test_instalment_that_was_partly_repaid(self):
		e, loan = self.borrower()
		self.repay(loan, 1000)
		entry = self.generate()["payroll_entry"]
		self.submit(entry)
		self.check(entry)
		self.assertAlmostEqual(self.slips(entry)[0].total_loan_repayment, 5331 - 1000, 0)

	def repay(self, loan, amount):
		r = frappe.get_doc({"doctype": "Loan Repayment", "against_loan": loan, "value_date": self.period[1], "posting_date": self.period[1], "amount_paid": amount, "company": COMPANY}).insert()
		r.submit()
		frappe.db.commit()

	def test_repayment_changed_after_the_review(self):
		e, loan = self.borrower()
		entry = self.generate()["payroll_entry"]
		snapshot = self.seen(entry, True)["snapshot"]
		self.repay(loan, 1000)
		before = facts()
		self.assertIn("changed since the review", self.submit(entry, ok=False, snapshot=snapshot))
		self.assertEqual(facts(), before)
		self.assertIn("loan repayment", self.preview()["submissions"][0]["changes"][0]["reason"])


class TestAccounting(SubmissionCase):
	def test_preview_equals_the_ledger(self):
		for i in range(3):
			fx.employee(f"E{i}", 20000 + i * 777.77)
		entry = self.generate()["payroll_entry"]
		preview = self.seen(entry, True)["accounting"]
		booked = api.get_payroll_submission(self.submit(entry))["data"]["ledger"][0]["lines"]
		self.assertEqual(booked, preview["accrual"])

	def test_employee_wise_with_loan(self):
		self.settings(process_payroll_accounting_entry_based_on_employee=1)
		a = fx.employee("A", 50000)
		fx.loan(a, amount=60000, first_due=self.period[1])
		b = fx.employee("B", 30000)
		entry = self.generate()["payroll_entry"]
		self.submit(entry)
		for e in (a, b):
			net = frappe.db.get_value("Salary Slip", {"employee": e, "docstatus": 1}, "net_pay")
			accrued = gl(self.payable, party=e)
			repaid = sum(frappe.get_all("Loan Repayment", {"applicant": e, "docstatus": 1}, "amount_paid", pluck="amount_paid"))
			self.assertAlmostEqual(-accrued - (0 if gl(self.payable, party=e, voucher_type="Loan Repayment") else repaid), net, 1)
		self.assertAlmostEqual(gl(self.payable), -sum(s.net_pay for s in self.slips(entry)), 1)

	def test_more_than_100_rows(self):
		self.settings(process_payroll_accounting_entry_based_on_employee=1)
		for i in range(110):
			fx.employee(f"Many {i:03}", 10000 + i)
		with mock.patch.object(jobs, "needed", return_value=False):
			entry = self.generate()["payroll_entry"]
			record = self.submit(entry)
		journals = frappe.get_all("Payroll Submission Document", {"parent": record, "document_type": "Journal Entry"}, pluck="document_name")
		self.assertEqual({frappe.db.get_value("Journal Entry", j, "docstatus") for j in journals}, {1})
		self.assertGreater(max(frappe.db.count("Journal Entry Account", {"parent": j}) for j in journals), 100)
		self.assertAlmostEqual(gl(self.payable), -sum(s.net_pay for s in self.slips(entry)), 1)

	def test_several_cost_centers(self):
		parent = frappe.db.get_value("Cost Center", {"company": COMPANY, "is_group": 1})
		second = fx._once("Cost Center", {"cost_center_name": "STPT Two", "company": COMPANY}, cost_center_name="STPT Two", company=COMPANY, parent_cost_center=parent)
		fx.employee("A", 30000)
		fx.employee("B", 20000, payroll_cost_center=second)
		entry = self.generate()["payroll_entry"]
		self.submit(entry)
		journal = self.slips(entry)[0].journal_entry
		spent = {c: sum(g.debit for g in frappe.get_all("GL Entry", {"voucher_no": journal, "cost_center": c}, "debit")) for c in (second, frappe.db.get_value("Company", COMPANY, "cost_center"))}
		self.assertEqual(spent[second], 20000)
		self.assertEqual(sum(spent.values()), 50000)

	def test_salary_split_over_cost_centers(self):
		"""HRMS rounds each account and cost center. Many small differences are not an unexplained amount."""
		parent = frappe.db.get_value("Cost Center", {"company": COMPANY, "is_group": 1})
		centers = [frappe.db.get_value("Company", COMPANY, "cost_center"), *(fx._once("Cost Center", {"cost_center_name": n, "company": COMPANY}, cost_center_name=n, company=COMPANY, parent_cost_center=parent) for n in ("STPT Two", "STPT Three"))]
		for i in range(7):
			e = fx.employee(f"E{i}", 10000 + i * 1111.11 + 0.07)
			a = frappe.get_doc("Salary Structure Assignment", {"employee": e, "docstatus": 1})
			for c, share in zip(centers, (33, 33, 34)):
				a.append("payroll_cost_centers", {"cost_center": c, "percentage": share}).db_insert()
		frappe.db.commit()
		accounts = {}
		for component in ("STPT Basic", "STPT PF"):  # one line for each account and cost center
			row = frappe.db.get_value("Salary Component Account", {"parent": component, "company": COMPANY}, ["name", "account"], as_dict=True)
			accounts[row.name] = row.account
		pf = list(accounts)[1]
		frappe.db.set_value("Salary Component Account", pf, "account", fx.account(COMPANY, fx.ABBR, "STPT PF Payable", "Current Liabilities", "Liability"))
		frappe.db.commit()
		self.addCleanup(lambda: (frappe.db.set_value("Salary Component Account", pf, "account", accounts[pf]), frappe.db.commit()))
		entry = self.generate()["payroll_entry"]
		self.submit(entry)
		journal = self.slips(entry)[0].journal_entry
		self.assertEqual(frappe.db.count("Journal Entry Account", {"parent": journal}), 7)
		# The worst case that rounding can cause is accepted, one more cent for each line is not.
		data, slips = preflight.load(entry)
		for cents, accepted in ((0.03, True), (0.1, False)):
			line = frappe.db.get_value("Journal Entry Account", {"parent": journal, "account": self.payable}, ["name", "credit"], as_dict=True)
			frappe.db.set_value("Journal Entry Account", line.name, "credit", line.credit + cents)
			with self.subTest(cents=cents):
				if accepted:
					submission.verification._payable(data, slips, {journal}, [])
				else:
					self.assertRaises(frappe.ValidationError, submission.verification._payable, data, slips, {journal}, [])
			frappe.db.rollback()

	def employer_structure(self):
		expense = frappe.db.get_value("Salary Component Account", {"parent": "STPT Basic", "company": COMPANY}, "account")
		liability = fx.account(COMPANY, fx.ABBR, "STPT Employer PF Payable", "Current Liabilities", "Liability")
		fx._once("Salary Component", "STPT Employer PF", salary_component="STPT Employer PF", salary_component_abbr="STEP", type="Employer Contribution", depends_on_payment_days=0,
			accounts=[{"company": COMPANY, "account": expense, "liability_account": liability}])
		name = "STPT With Employer PF"
		if not frappe.db.exists("Salary Structure", name):
			s = frappe.get_doc({"doctype": "Salary Structure", "__newname": name, "company": COMPANY, "currency": "INR", "is_active": "Yes", "payroll_frequency": "Monthly",
				"earnings": [{"salary_component": "STPT Basic", "abbr": "STB", "amount_based_on_formula": 1, "formula": "base", "depends_on_payment_days": 1}],
				"employer_contributions": [{"salary_component": "STPT Employer PF", "abbr": "STEP", "amount_based_on_formula": 1, "formula": "STB * 0.1"}]}).insert()
			s.submit()
		return name, expense, liability

	def test_failure_in_the_employer_journal(self):
		"""The second Journal Entry fails: the first one and the slips go too."""
		fx.employee("A", 40000, structure=self.employer_structure()[0])
		entry = self.generate()["payroll_entry"]
		snapshot, before, calls = self.seen(entry, True)["snapshot"], facts(), []
		journal = type(frappe.new_doc("Journal Entry"))
		original = journal.on_submit

		def second_fails(doc):
			original(doc)
			calls.append(doc.name)
			if len(calls) == 2:
				raise Boom("employer journal")

		with mock.patch.object(journal, "on_submit", second_fails):
			self.submit(entry, ok=False, snapshot=snapshot)
		self.assertEqual((len(calls), facts()), (2, before))

	def test_employer_contribution(self):
		name, expense, liability = self.employer_structure()
		fx.employee("A", 40000, structure=name)
		entry = self.generate()["payroll_entry"]
		seen = self.seen(entry, True)
		self.assertEqual((seen["totals"]["employer_contribution"], seen["totals"]["net_pay"], seen["accounting"]["journal_entries"]), (4000, 40000, 2))
		self.submit(entry)
		self.assertEqual((gl(liability), gl(self.payable), gl(expense)), (-4000, -40000, 44000))
		self.assertEqual({d.purpose for d in frappe.get_last_doc("Payroll Submission").documents if d.document_type == "Journal Entry"}, {"Salary accrual", "Employer contribution"})

	def test_native_salary_payment(self):
		"""The run is left as HRMS expects it. Nothing here pays anybody."""
		a = fx.employee("A", 50000)
		fx.loan(a, amount=60000, first_due=self.period[1])
		fx.employee("B", 30000)
		left_out = fx.employee("C", 20000)
		entry = self.generate()["payroll_entry"]
		self.exclude(left_out, reason="Payment on hold")
		self.submit(entry)
		payment = self.pay(entry)
		net = sum(s.net_pay for s in self.slips(entry))
		self.assertAlmostEqual(payment.total_debit, net, 0)
		self.assertFalse([x for x in payment.accounts if x.party == left_out])
		self.assertAlmostEqual(gl(self.payable), 0, 1)
		self.assertEqual(self.preview()["payroll"]["status"], "payment_completed")


class Boom(Exception):
	pass


class TestRollback(SubmissionCase):
	"""Whatever fails, and wherever: the database is as before, except for the failed attempt."""

	def setUp(self):
		super().setUp()
		a = fx.employee("A", 50000)
		fx.loan(a, amount=60000, first_due=self.period[1], posted=False)
		fx.employee("B", 30000)
		fx.employee("C", 20000)
		self.entry = self.generate()["payroll_entry"]

	def broken(self, target, attribute, after=1, error=Boom("boom")):
		"""Fail after the n-th call has done its work."""
		original, calls = getattr(target, attribute), []

		def wrapped(*args, **kwargs):
			result = original(*args, **kwargs)
			calls.append(1)
			if len(calls) == after:
				raise error
			return result

		seen = self.seen(self.entry, True)
		before = facts()
		with mock.patch.object(target, attribute, wrapped):
			message = self.submit(self.entry, ok=False, snapshot=seen["snapshot"])
		self.assertGreaterEqual(len(calls), after, f"{attribute} was never reached")
		self.assertEqual(facts(), before)
		record = frappe.get_last_doc("Payroll Submission")
		self.assertEqual((record.status, record.documents), ("Failed", []))
		self.assertTrue(record.error)
		return message

	def controller(self, doctype):
		return type(frappe.new_doc(doctype))

	def test_every_stage(self):
		from erpnext.accounts import general_ledger

		slip, demand, repayment, journal = (self.controller(d) for d in ("Salary Slip", "Loan Demand", "Loan Repayment", "Journal Entry"))
		for target, attribute, after in (
			(slip, "on_submit", 1), (slip, "on_submit", 3), (demand, "on_submit", 1), (repayment, "on_submit", 1), (journal, "on_submit", 1),
			(general_ledger, "save_entries", 1), (submission, "_accrue", 1), (submission.verification, "verify", 1), (submission, "_finish", 1),
		):
			with self.subTest(at=f"{attribute} {after}"):
				self.broken(target, attribute, after)
		self.submit(self.entry)
		self.assertEqual(len(self.slips(self.entry)), 3)
		self.assertEqual(frappe.db.count("Loan Repayment", {"company": COMPANY, "docstatus": 1}), 1)

	def test_worker_timeout(self):
		from rq.timeouts import JobTimeoutException

		self.broken(submission, "_accrue", error=JobTimeoutException("timeout"))

	def test_verification_finds_a_wrong_document(self):
		original = submission._accrue

		def tampered(change):
			def wrapped(name, slips):
				journals = original(name, slips)
				change(journals)
				return journals
			return wrapped

		for change in (
			lambda j: frappe.db.set_value("Salary Slip", self.slips(self.entry)[0].name, "docstatus", 0),
			lambda j: frappe.db.set_value("Journal Entry", j[0], "docstatus", 0),
			lambda j: frappe.db.delete("GL Entry", {"voucher_no": j[0]}),
			lambda j: frappe.db.set_value("Salary Slip Loan", {"parenttype": "Salary Slip", "loan_repayment_entry": ["is", "set"]}, "loan_repayment_entry", None),
			lambda j: frappe.db.delete("GL Entry", {"voucher_type": "Loan Repayment", "company": COMPANY}),
			lambda j: frappe.db.set_value("Loan Repayment", {"company": COMPANY}, "amount_paid", 1),
		):
			snapshot, before = self.seen(self.entry, True)["snapshot"], facts()
			with mock.patch.object(submission, "_accrue", tampered(change)):
				self.assertIn("The final check found a problem", self.submit(self.entry, ok=False, snapshot=snapshot))
			self.assertEqual(facts(), before)

	def test_connection_lost_before_the_commit(self):
		"""The process dies: the database undoes the transaction and frees the lock."""
		import subprocess
		import sys

		snapshot, before = self.seen(self.entry, True)["snapshot"], facts()
		frappe.db.commit()
		code = (f"import os, frappe; frappe.init({frappe.local.site!r}, sites_path={frappe.local.sites_path!r}); frappe.connect(); frappe.set_user('Administrator'); frappe.flags.in_test = True\n"
			"from st_automation.payroll import submission\nsubmission._finish = lambda *a: os._exit(9)\n"
			f"submission.start({self.entry!r}, {snapshot!r})")
		self.assertEqual(subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=120).returncode, 9)
		frappe.db.commit()
		self.assertEqual(facts(), before)
		self.assertEqual(frappe.db.get_value("Payroll Submission", {"payroll_entry": self.entry}, "status"), "Processing")
		for _ in range(50):  # the server frees the lock when it has undone the lost connection
			if self.preview()["submissions"][0]["status"] == "Failed":
				break
			time.sleep(0.2)
		self.submit(self.entry)
		self.assertEqual(len(self.slips(self.entry)), 3)

	def test_error_after_the_commit_is_not_a_failure(self):
		with mock.patch.object(payslips, "start", side_effect=Boom("mail")), self.assertRaises(Boom):
			submission.start(self.entry, self.seen(self.entry)["snapshot"])
		self.assertEqual(frappe.db.get_value("Payroll Submission", {"payroll_entry": self.entry}, "status"), "Completed")


class TestPayslips(SubmissionCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value("Payroll Settings", "email_salary_slip_to_employee", 1)
		fx._once("Email Account", {"default_outgoing": 1}, email_account_name="STPT", email_id="stpt@example.com", enable_outgoing=1, default_outgoing=1, smtp_server="localhost", awaiting_password=1)
		frappe.db.delete("Email Queue")
		frappe.db.commit()
		self.addCleanup(lambda: (frappe.db.set_single_value("Payroll Settings", "email_salary_slip_to_employee", 0), frappe.db.delete("Email Queue"), frappe.db.commit()))
		self.a = fx.employee("A", personal_email="stpt_a@example.com", prefered_contact_email="Personal Email")
		self.entry = self.generate()["payroll_entry"]

	def mails(self):
		return frappe.get_all("Email Queue", {"reference_doctype": "Salary Slip"}, ["name", "reference_name", "attachments", "status"])

	def test_one_email_with_pdf(self):
		record = self.submit(self.entry)
		payslips.send(record)
		payslips.send(record)
		mail, = self.mails()
		self.assertEqual(mail.reference_name, self.slips(self.entry)[0].name)
		self.assertIn("application/pdf", frappe.db.get_value("Email Queue", mail.name, "message").lower())
		self.assertEqual(api.get_payroll_submission(record)["data"]["payslips"]["queued"], 1)

	def test_switched_off(self):
		frappe.db.set_single_value("Payroll Settings", "email_salary_slip_to_employee", 0)
		frappe.db.commit()
		with mock.patch.object(frappe, "enqueue") as queue:
			record = self.submit(self.entry)
		self.assertFalse([c for c in queue.call_args_list if "payslips" in str(c)])
		self.assertEqual(self.mails(), [])
		self.assertFalse(api.get_payroll_submission(record)["data"]["payslips"]["enabled"])

	def test_failure_keeps_the_payroll_and_can_be_retried(self):
		with mock.patch.object(type(frappe.new_doc("Salary Slip")), "email_salary_slip", side_effect=Boom("printer on fire")):
			record = self.submit(self.entry)
			payslips.send(record)
		self.assertEqual(len(self.slips(self.entry)), 1)
		seen = api.get_payroll_submission(record)["data"]["payslips"]
		self.assertEqual((seen["failed"], seen["problems"][0]["reason"], seen["can_retry"]), (1, "printer on fire", True))
		before = {k: v for k, v in facts().items() if k != "Email Queue"}
		self.assertEqual(api.retry_payslip_emails(record)["status"], "success")
		payslips.send(record)
		self.assertEqual(len(self.mails()), 1)
		self.assertEqual({k: v for k, v in facts().items() if k != "Email Queue"}, before)
		self.assertEqual(api.retry_payslip_emails(record)["status"], "error")

	def seen_mail(self, record):
		frappe.db.commit()
		return api.get_payroll_submission(record)["data"]["payslips"]

	def test_late_worker_is_not_a_failure(self):
		record = self.submit(self.entry)
		with mock.patch.object(payslips, "is_job_enqueued", return_value=True):  # however long it waits
			frappe.db.set_value("Payroll Submission", record, "completed_on", add_days(frappe.utils.now_datetime(), -3))
			seen = self.seen_mail(record)
			self.assertEqual((seen["waiting"], seen["failed"], seen["lost"], seen["can_retry"]), (1, 0, False, False))
			self.assertEqual(api.retry_payslip_emails(record)["status"], "error")
		with mock.patch.object(payslips, "is_job_enqueued", return_value=False):
			self.assertTrue(self.seen_mail(record)["can_retry"])
			self.assertEqual(api.retry_payslip_emails(record)["status"], "success")
		for _ in range(3):  # the late job, the job of the retry, and one more
			payslips.send(record)
		self.assertEqual(len(self.mails()), 1)
		self.assertEqual(api.retry_payslip_emails(record)["status"], "error")

	def test_queue_that_cannot_be_reached_is_not_a_failure(self):
		record = self.submit(self.entry)
		with mock.patch.object(payslips, "is_job_enqueued", side_effect=payslips.RedisError):
			self.assertFalse(self.seen_mail(record)["can_retry"])

	def worker(self, record, before=""):
		import subprocess
		import sys

		frappe.db.commit()
		code = (f"import os, time, frappe; frappe.init({frappe.local.site!r}, sites_path={frappe.local.sites_path!r}); frappe.connect(); frappe.set_user('Administrator')\n"
			f"from st_automation.payroll import payslips\n{before}\npayslips.send({record!r})")
		return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

	def test_worker_killed_after_making_the_email(self):
		record = self.submit(self.entry)
		killed = self.worker(record, "made = payslips._mail\npayslips._mail = lambda slip: os._exit(9) if made(slip) else None")
		killed.communicate(timeout=90)
		self.assertEqual(killed.returncode, 9)
		frappe.db.commit()
		self.assertEqual(self.mails(), [])
		with mock.patch.object(payslips, "is_job_enqueued", return_value=False):
			self.assertEqual(api.retry_payslip_emails(record)["status"], "success")
		payslips.send(record)
		self.assertEqual(len(self.mails()), 1)

	def test_workers_at_the_same_time(self):
		record = self.submit(self.entry)
		running = [self.worker(record, "made = payslips._mail\npayslips._mail = lambda slip: (time.sleep(1), made(slip))[1]") for _ in range(3)]
		self.assertEqual([(w.communicate(timeout=90)[1][-300:], w.returncode)[1] for w in running], [0, 0, 0])
		frappe.db.commit()
		self.assertEqual(len(self.mails()), 1)

	def test_uncertain_delivery_is_not_repeated(self):
		record = self.submit(self.entry)
		payslips.send(record)
		mail, = self.mails()
		for status, error, state, again in (
			("Sending", None, "queued", False), ("Sent", None, "sent", False), ("Error", "smtplib.SMTPServerDisconnected: Connection unexpectedly closed", "unclear", False),
			("Error", "smtplib.SMTPRecipientsRefused", "failed", True),
		):
			with self.subTest(status=status, error=error):
				frappe.db.set_value("Email Queue", mail.name, {"status": status, "error": error})
				seen = self.seen_mail(record)
				self.assertEqual((seen[state], seen["can_retry"]), (1, again))
				self.assertEqual(api.retry_payslip_emails(record)["status"], "success" if again else "error")
		self.assertEqual([(m.name, m.status) for m in self.mails()], [(mail.name, "Not Sent")])  # the same email again, not a second one
		self.assertEqual(api.retry_payslip_emails(record)["status"], "error")  # the next administrator
		frappe.db.delete("Email Queue")
		seen = self.seen_mail(record)
		self.assertEqual((seen["unclear"], seen["can_retry"]), (1, False))
		payslips.send(record)
		self.assertEqual(self.mails(), [])

	def test_no_address_and_failed_submission(self):
		b = fx.employee("B")
		self.exclude(self.a, reason="Payment on hold")
		api.reinclude_employee(COMPANY, *self.period, self.a, self.preview()["snapshot"])
		self.exclude(self.a, reason="Payment on hold")
		self.assertTrue(b)
		self.period = fx.month(-2)
		entry = self.generate()["payroll_entry"]
		with mock.patch.object(submission, "_finish", side_effect=Boom("x")):
			self.submit(entry, ok=False)
		self.assertEqual(self.mails(), [])
		record = self.submit(entry)
		payslips.send(record)
		self.assertEqual([m.reference_name for m in self.mails()], [frappe.db.get_value("Salary Slip", {"employee": self.a, "payroll_entry": entry})])
		self.assertEqual(api.get_payroll_submission(record)["data"]["payslips"]["no_address"], 1)


class TestSupplementary(SubmissionCase):
	def test_several_runs(self):
		a, b, c = fx.employee("A"), fx.employee("B", 40000), fx.employee("C", 30000)
		main = self.generate()["payroll_entry"]
		self.exclude(b, c, reason="Payment on hold")
		self.assertIn("officially completed", self.generate(ok=False, employees=json.dumps([b])))
		self.submit(main)
		first = self.generate(employees=json.dumps([b]))["payroll_entry"]
		p = self.preview()["payroll"]["submission"]
		self.assertEqual((p["payroll_entry"], p["run_type"], p["employees"]), (first, "Supplementary", 1))
		self.submit(first)
		self.assertEqual({x.employee: x.status for x in frappe.get_all("Payroll Exclusion", {"company": COMPANY}, ["employee", "status"])}, {b: "Resolved", c: "Excluded"})
		self.assertIn("salary slip already", self.generate(ok=False, employees=json.dumps([b])))
		second = self.generate(employees=json.dumps([c]))["payroll_entry"]
		self.submit(second)
		self.assertEqual({len(self.slips(x)) for x in (main, first, second)}, {1})
		self.assertEqual(gl(self.payable), -flt((50000 + 40000 + 30000) * 0.99, 2))
		self.assertEqual(a, self.slips(main)[0].employee)
		for run in (main, first, second):
			self.assertAlmostEqual(self.pay(run).total_debit, self.slips(run)[0].net_pay, 0)
		self.assertAlmostEqual(gl(self.payable), 0, 1)

	def test_main_payroll_that_became_empty(self):
		"""B was re-included into a run of its own, then the only employee of the main run left."""
		a, b = fx.employee("A"), fx.employee("B")
		self.exclude(b)
		self.generate()
		api.reinclude_employee(COMPANY, *self.period, b, self.preview()["snapshot"])
		self.exclude(a)
		run = frappe.db.get_value("Salary Slip", {"employee": b, "docstatus": 0}, "payroll_entry")
		self.assertTrue(self.preview()["payroll"]["submission"]["allowed"])
		self.submit(run)
		self.assertEqual([s.employee for s in self.slips(run)], [b])

	def test_failed_supplementary_keeps_the_exclusion(self):
		fx.employee("A")
		b = fx.employee("B")
		main = self.generate()["payroll_entry"]
		self.exclude(b)
		self.submit(main)
		extra = self.generate(employees=json.dumps([b]))["payroll_entry"]
		before = facts()
		with mock.patch.object(submission.verification, "verify", side_effect=Boom("x")):
			self.submit(extra, ok=False)
		self.assertEqual(facts(), before)
		self.assertEqual(frappe.db.get_value("Payroll Exclusion", {"employee": b}, "status"), "Supplementary Drafted")
		self.assertTrue(self.preview()["payroll"]["main_completed"])

	def test_supplementary_loan_is_repaid_once(self):
		fx.employee("A")
		b = fx.employee("B")
		loan = fx.loan(b, amount=60000, first_due=self.period[1])
		main = self.generate()["payroll_entry"]
		self.exclude(b)
		self.submit(main)
		self.assertFalse(frappe.db.exists("Loan Repayment", {"against_loan": loan}))
		self.submit(self.generate(employees=json.dumps([b]))["payroll_entry"])
		self.assertEqual(frappe.db.count("Loan Repayment", {"against_loan": loan, "docstatus": 1}), 1)
