"""Who may see and prepare which payroll, with real users, roles and User Permissions."""
import frappe
from frappe.utils import getdate, nowdate

from st_automation.api import payroll as api
from st_automation.api import salary_structure
from st_automation.payroll import access, drafts, extensions
from st_automation.tests import payroll_fixtures as fx
from st_automation.tests.payroll_fixtures import COMPANY, OTHER, PayrollCase, as_user

setUpModule = fx.set_up_module
STAFF = ("hr_user", "payroll", "hr", "accounts", "system")


class AccessCase(PayrollCase):
	def setUp(self):
		super().setUp()
		self.a, self.b = fx.employee("Ours"), fx.employee("Theirs", company=OTHER)
		frappe.db.commit()

	def denied(self, call):
		with self.assertRaises(frappe.PermissionError):
			call()
		frappe.db.rollback()

	def dashboard(self, company):
		today = getdate(nowdate())
		return api.get_payroll_dashboard_summary(company, today.month, today.year)

	def company_calls(self, company):
		"""Everything that shows totals or the pay of everyone in a company."""
		return {
			"dashboard": lambda: self.dashboard(company),
			"eligibility": lambda: api.get_payroll_eligibility(company, *self.period),
			"progress": lambda: api.get_payroll_progress(company),
			"generate": lambda: api.run_payroll_and_report(company, *self.period),
		}


class TestUserPermissions(AccessCase):
	def open_companies(self, user="hr"):
		out = set()
		with as_user(user):
			for company in (COMPANY, OTHER):
				try:
					self.preview(company=company)
					self.dashboard(company)
					out.add(company)
				except frappe.PermissionError:
					frappe.db.rollback()
		return out

	def test_no_restrictions(self):
		for user in STAFF:
			self.assertEqual(self.open_companies(user), {COMPANY, OTHER}, user)

	def test_one_and_several_global_companies(self):
		self.allow("hr", "Company", COMPANY)
		self.assertEqual(self.open_companies(), {COMPANY})
		with as_user("hr"):
			for name, call in self.company_calls(OTHER).items():
				with self.subTest(name):
					self.denied(call)
			self.assertEqual({e["name"] for e in api.get_active_employees()["data"]}, {self.a})
			self.assertEqual(self.generate()["created"], 1)
		self.allow("hr", "Company", OTHER)
		self.assertEqual(self.open_companies(), {COMPANY, OTHER})

	def test_permission_for_one_document_type_restricts_only_that_type(self):
		"""The former code merged them: any company named for any type was open for every type."""
		self.generate()
		self.generate(company=OTHER)
		for doctype, reader in (
			("Employee", lambda: {e["name"] for e in api.get_active_employees()["data"]}),
			("Salary Slip", lambda: {s["employee"] for s in api.get_salary_slips_summary()["data"]["slips"]}),
			("Salary Structure Assignment", lambda: {r["employee"] for r in api.get_recent_salary_structure_assignments()["data"]}),
		):
			with self.subTest(doctype):
				frappe.db.delete("User Permission", {"user": "stpt_hr@example.com"})
				self.allow("hr", "Company", COMPANY, applicable_for=doctype)
				self.assertEqual(self.open_companies(), {COMPANY})
				with as_user("hr"):
					self.assertEqual(reader(), {self.a})
					others = {e["name"] for e in api.get_active_employees()["data"]}
					self.assertEqual(others, {self.a} if doctype == "Employee" else {self.a, self.b})

	def test_different_companies_for_different_document_types_open_neither(self):
		self.allow("hr", "Company", COMPANY, applicable_for="Employee")
		self.allow("hr", "Company", OTHER, applicable_for="Salary Slip")
		self.assertEqual(self.open_companies(), set())

	def test_permission_for_an_unrelated_type_changes_nothing(self):
		self.allow("hr", "Company", OTHER, applicable_for="Sales Invoice")
		self.assertEqual(self.open_companies(), {COMPANY, OTHER})

	def test_additional_salary_and_loan_limits_block_preparing_but_not_viewing(self):
		for doctype in ("Additional Salary", "Loan"):
			with self.subTest(doctype):
				frappe.db.delete("User Permission", {"user": "stpt_hr@example.com"})
				self.allow("hr", "Company", OTHER, applicable_for=doctype)
				with as_user("hr"):
					self.preview()
					self.denied(self.company_calls(COMPANY)["generate"])
					self.assertEqual(self.dashboard(COMPANY)["data"]["total_incentives_amount"], 0)
					self.assertEqual(self.generate(company=OTHER)["created"], 1)
				frappe.db.sql("delete from `tabSalary Slip` where company = %s", OTHER)
				frappe.db.commit()

	def test_restricted_employee_sees_no_company_totals(self):
		self.generate()
		colleague = fx.employee("Colleague")
		for doctype in (None, "Employee", "Salary Slip"):
			with self.subTest(doctype):
				frappe.db.delete("User Permission", {"user": "stpt_hr@example.com"})
				self.allow("hr", "Employee", colleague, applicable_for=doctype)
				with as_user("hr"):
					for company in (COMPANY, OTHER):
						for call in self.company_calls(company).values():
							self.denied(call)
					if doctype != "Employee":
						self.assertEqual(api.get_salary_slips_summary(COMPANY)["data"]["slips"], [])
					if doctype != "Salary Slip":
						self.assertEqual([e["name"] for e in api.get_active_employees()["data"]], [colleague])
						self.denied(lambda: api.quick_add_incentive(self.a, 100))
						self.denied(lambda: api.get_loan_preview(self.a, 1000, 10))

	def test_department_limit_hides_company_totals_too(self):
		department = frappe.db.get_value("Department", {"company": COMPANY})
		frappe.db.set_value("Employee", self.a, "department", frappe.db.get_value("Department", {"company": COMPANY, "name": ["!=", department]}))
		self.allow("hr", "Department", department)
		self.assertEqual(self.open_companies(), {OTHER} if frappe.db.get_value("Employee", self.b, "department") is None else set())

	def test_permission_removed_after_the_preview(self):
		with as_user("hr"):
			p = self.preview()
		request = {"eligibility_snapshot": p["snapshot"], "acknowledged_excluded": []}
		self.allow("hr", "Company", OTHER)
		with as_user("hr"):
			self.denied(lambda: api.run_payroll_and_report(COMPANY, *self.period, **request))
		frappe.db.delete("User Permission", {"user": "stpt_hr@example.com"})
		self.addCleanup(fx.restore_access)
		fx.set_roles("hr", "Accounts Manager")
		with as_user("hr"):
			self.denied(lambda: api.run_payroll_and_report(COMPANY, *self.period, **request))
		self.assertEqual(frappe.db.count("Salary Slip", {"company": COMPANY}), 0)

	def test_overlapping_roles_add_actions_and_keep_restrictions(self):
		self.addCleanup(fx.restore_access)
		fx.set_roles("accounts", "Accounts Manager", "HR User")
		self.allow("accounts", "Company", COMPANY)
		with as_user("accounts"):
			self.assertEqual({a for a in access.ROLES if access.can(a)}, {"view", "prepare", "view_loans", "view_exclusions", "view_accounting"})
			self.denied(lambda: self.preview(company=OTHER))
			self.assertEqual(self.generate()["created"], 1)
			self.assertFalse(access.can("submit"))

	def test_slip_print_follows_the_document(self):
		ours = self.generate()["rows"][0]["salary_slip"]
		theirs = self.generate(company=OTHER)["rows"][0]["salary_slip"]
		self.allow("hr", "Company", COMPANY)
		with as_user("hr"):
			self.assertEqual(api.get_salary_slip_print_html(ours)["status"], "success")
			refused = api.get_salary_slip_print_html(theirs)
			self.assertEqual((refused["status"], refused["data"]), ("error", {}))
		with as_user("nobody"):
			self.assertEqual(api.get_salary_slip_print_html(ours)["status"], "error")

	def test_filters_give_what_frappe_gives(self):
		"""Same rows as the native list for a role that can read the document type."""
		self.generate()
		self.generate(company=OTHER)
		self.addCleanup(fx.restore_access)
		cases = [("Company", COMPANY, None), ("Company", OTHER, "Salary Slip"), ("Employee", self.a, None), ("Employee", self.b, "Employee"),
			("Salary Structure", fx.STRUCTURE, None)]
		for case in cases:
			frappe.db.delete("User Permission", {"user": "stpt_hr@example.com"})
			self.allow("hr", *case)
			for strict in (0, 1):
				frappe.db.set_single_value("System Settings", "apply_strict_user_permissions", strict)
				frappe.clear_cache()
				with as_user("hr"):
					for doctype in ("Employee", "Salary Slip", "Salary Structure", "Salary Structure Assignment"):
						with self.subTest(case=case, doctype=doctype, strict=strict):
							native = set(frappe.get_list(doctype, pluck="name", limit_page_length=0))
							self.assertEqual(set(frappe.get_all(doctype, filters=access.filters(doctype), pluck="name")), native)

	def test_salary_structures_follow_the_company(self):
		self.allow("hr", "Company", COMPANY, applicable_for="Salary Structure")
		with as_user("hr"):
			names = {s["name"] for s in salary_structure.list_salary_structures()["data"]}
			self.assertIn(fx.STRUCTURE, names)
			self.assertNotIn("STPO Monthly", names)
			self.denied(lambda: salary_structure.get_salary_structure("STPO Monthly"))
			self.denied(lambda: salary_structure.delete_salary_structure("STPO Monthly"))
			self.denied(lambda: salary_structure.save_salary_structure({"company": OTHER, "structure_name": "X"}))
		self.assertTrue(frappe.db.exists("Salary Structure", "STPO Monthly"))


class TestLoanAccess(AccessCase):
	def setUp(self):
		super().setUp()
		self.loan = fx.loan(self.a)
		customer = fx._once("Customer", "STPT Customer", customer_name="STPT Customer", customer_type="Individual")
		other = frappe.copy_doc(frappe.get_doc("Loan", self.loan))
		other.update({"applicant_type": "Customer", "applicant": customer, "repay_from_salary": 0, "status": "Sanctioned"})
		other.insert()
		other.submit()
		self.customer_loan = other.name
		frappe.db.commit()

	def test_role_matrix_through_every_door(self):
		from frappe.client import get as rest_get
		from frappe.client import get_list as rest_list
		from frappe.desk.query_report import run as run_report
		from frappe.desk.reportview import get as desk_list

		for user in STAFF:
			with as_user(user), self.subTest(user):
				self.denied(lambda: rest_list("Loan"))
				self.denied(lambda: rest_get("Loan", self.loan))
				self.denied(lambda: frappe.get_doc("Loan", self.loan).check_permission("read"))
				frappe.local.form_dict = frappe._dict(doctype="Loan", fields='["name"]')
				self.denied(desk_list)
				if user not in ("accounts",):
					self.denied(lambda: run_report("Loan Outstanding Report", {"company": COMPANY}))
				if user == "hr_user":
					self.denied(lambda: api.get_active_loans(COMPANY))
					self.denied(lambda: api.get_loan_details(self.loan))
					self.denied(lambda: api.disburse_loan(self.loan))
					self.assertIsNone(self.dashboard(COMPANY)["data"]["active_loans_count"])
				else:
					self.assertEqual([l["name"] for l in api.get_active_loans(COMPANY)["data"]], [self.loan])
					self.assertEqual(api.get_loan_details(self.loan)["data"]["applicant"], self.a)
					self.denied(lambda: api.get_loan_details(self.customer_loan))
					self.assertEqual(self.dashboard(COMPANY)["data"]["active_loans_count"], 1)
		with as_user("nobody"):
			self.denied(lambda: api.get_active_loans(COMPANY))
			self.denied(lambda: api.get_loan_details(self.loan))

	def test_details_are_a_short_list_of_fields(self):
		with as_user("payroll"):
			data = api.get_loan_details(self.loan)["data"]
		self.assertEqual(set(data), {"name", "applicant", "applicant_name", "status", "loan_amount", "monthly_repayment_amount",
			"total_amount_paid", "posting_date", "disbursement_date", "repayment_periods", "repayment_schedule", "outstanding_principal"})
		self.assertEqual({frozenset(r) for r in data["repayment_schedule"]}, {frozenset({"payment_date", "total_payment", "is_paid"})})

	def test_company_and_employee_limits(self):
		for case, visible in ((("Company", OTHER, "Loan"), False), (("Company", COMPANY, "Loan"), True), (("Company", OTHER, "Employee"), False),
				(("Company", OTHER, "Salary Slip"), True), (("Employee", self.b, None), False), (("Employee", self.a, "Loan"), True),
				(("Employee", self.b, "Loan"), False)):
			with self.subTest(case):
				frappe.db.delete("User Permission", {"user": "stpt_payroll@example.com"})
				self.allow("payroll", *case)
				with as_user("payroll"):
					self.assertEqual([l["name"] for l in api.get_active_loans()["data"]], [self.loan] if visible else [])
					if visible:
						self.assertEqual(api.get_loan_details(self.loan)["status"], "success")
					else:
						self.denied(lambda: api.get_loan_details(self.loan))

	def test_calculation_lends_the_loan_and_takes_it_back(self):
		seen = []
		real = drafts._new_slip

		def spy(entry, employee):
			seen.append((frappe.has_permission("Loan", "read", doc=self.loan), frappe.has_permission("Loan", "read", doc=self.customer_loan)))
			return real(entry, employee)

		before = fx.fingerprint()
		with as_user("hr_user"), fx.mock.patch.object(drafts, "_new_slip", spy):
			row = self.generate()["rows"][0]
			self.assertGreater(row["loan_repayment"], 0)
			self.assertEqual(seen, [(True, False)])
			self.assertFalse(frappe.has_permission("Loan", "read", doc=self.loan))
		self.assertEqual(before, fx.fingerprint())  # includes DocShare

	def test_loan_hidden_from_the_user_stops_that_employee_only(self):
		plain = fx.employee("Plain")
		product_only = frappe.db.get_value("Loan Product", {"name": ["!=", fx.PRODUCT]}) or self.second_product()
		self.allow("payroll", "Loan Product", product_only)
		with as_user("payroll"):
			r = self.generate()
		self.assertEqual([x["employee"] for x in r["rows"]], [plain])
		self.assertIn("access to this Loan", r["failed"][0]["error"])

	def second_product(self):
		doc = frappe.copy_doc(frappe.get_doc("Loan Product", fx.PRODUCT))
		doc.update({"product_code": "STPT-LOAN-2", "product_name": "STPT-LOAN-2"})
		return doc.insert().name

	def test_the_app_leaves_loan_role_permissions_alone(self):
		"""The app adds none on installation, and `bench migrate` keeps what an administrator granted."""
		from st_automation import setup

		rows = lambda: frappe.get_all("Custom DocPerm", {"parent": "Loan"}, ["name", "role", "read", "write"], order_by="name")  # noqa: E731
		self.assertFalse({r.role for r in rows()} & {"HR User", "Payroll Manager", "HR Manager", "Accounts Manager", "System Manager"})
		self.addCleanup(fx.restore_access)
		frappe.get_doc({"doctype": "Custom DocPerm", "parent": "Loan", "parenttype": "DocType", "parentfield": "permissions",
			"role": "HR Manager", "permlevel": 0, "read": 1}).insert()
		granted = rows()
		frappe.clear_cache()
		setup.after_migrate()
		self.assertEqual(rows(), granted)
		with as_user("hr"):
			self.assertTrue(frappe.has_permission("Loan", "read", doc=self.loan))
