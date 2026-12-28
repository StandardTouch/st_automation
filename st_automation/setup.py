import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from st_automation.templates_setup import create_default_templates


def after_install():
	"""Runs automatically when the app is installed on a site."""
	setup_roles()
	setup_custom_fields()
	setup_default_settings()
	setup_exit_letters()
	setup_task_share()
	setup_loan_read()
	create_default_templates()


def after_migrate():
	"""Runs automatically after bench migrate."""
	setup_roles()
	setup_custom_fields()
	setup_default_settings()
	setup_exit_letters()
	setup_task_share()
	create_default_templates()


def setup_roles():
	"""Roles the app checks by name; HRMS v16 no longer ships them (BUG-13)."""
	for role in ("Payroll Manager", "Recruitment Manager"):
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)


def setup_custom_fields():
	"""
	Automatically creates all required custom fields on standard ERPNext DocTypes
	without requiring manual intervention.
	"""
	custom_fields = {
		"Employee": [
			{
				"fieldname": "onboarding_status_token",
				"label": "Onboarding Token",
				"fieldtype": "Data",
				"insert_after": "status",
				"read_only": 1,
				"no_copy": 1,
			},
			{
				"fieldname": "onboarding_status_token_expiry",
				"label": "Onboarding Token Expiry",
				"fieldtype": "Datetime",
				"insert_after": "onboarding_status_token",
				"read_only": 1,
			},
			{
				"fieldname": "probation_end_date",
				"label": "Probation End Date",
				"fieldtype": "Date",
				"insert_after": "date_of_joining",
			},
			{
				"fieldname": "biometric_enrolled",
				"label": "Biometric Enrolled",
				"fieldtype": "Check",
				"insert_after": "probation_end_date",
			}
		],
		"Interview": [
			{
				"fieldname": "feedback_token",
				"label": "Feedback Token Map",
				"fieldtype": "Long Text",
				"hidden": 1,
				"read_only": 1,
				"no_copy": 1,
			}
		],
		"Employee Separation": [
			{
				"fieldname": "exit_status_token",
				"label": "Exit Status Token",
				"fieldtype": "Data",
				"insert_after": "status",
				"read_only": 1,
				"no_copy": 1,
			},
			{
				"fieldname": "exit_status_token_expiry",
				"label": "Exit Status Token Expiry",
				"fieldtype": "Datetime",
				"insert_after": "exit_status_token",
				"read_only": 1,
			},
			{
				"fieldname": "rehire_eligible",
				"label": "Eligible for Rehire",
				"fieldtype": "Select",
				"options": "\\nYes\\nNo",
				"insert_after": "exit_status_token_expiry",
			}
		],
		"Job Applicant": [
			{
				"fieldname": "st_section_booking",
				"label": "Interview & Slot Booking",
				"fieldtype": "Section Break",
				"insert_after": "status",
				"collapsible": 1,
			},
			{
				"fieldname": "booking_token",
				"label": "Booking Token",
				"fieldtype": "Data",
				"insert_after": "st_section_booking",
				"read_only": 1,
				"no_copy": 1,
			},
			{
				"fieldname": "booking_token_expiry",
				"label": "Booking Token Expiry",
				"fieldtype": "Datetime",
				"insert_after": "booking_token",
				"read_only": 1,
			},
			{
				"fieldname": "talent_pool_tag",
				"label": "Talent Pool / Bench Tag",
				"fieldtype": "Select",
				"options": "\nShortlisted\nOn Bench\nFuture Pipeline\nRejected",
				"insert_after": "booking_token_expiry",
			},
			{
				"fieldname": "interview_rating_summary",
				"label": "Interview Rating Summary",
				"fieldtype": "Data",
				"insert_after": "talent_pool_tag",
				"read_only": 1,
			},
			{
				"fieldname": "booked_slot_time",
				"label": "Booked Slot Time",
				"fieldtype": "Datetime",
				"insert_after": "interview_rating_summary",
				"read_only": 1,
			},
			{
				"fieldname": "benched_from_status",
				"label": "Benched From (Status)",
				"fieldtype": "Data",
				"insert_after": "booked_slot_time",
				"read_only": 1,
				"hidden": 1,
				"no_copy": 1,
			},
			{
				"fieldname": "benched_from_stage",
				"label": "Benched From (Stage)",
				"fieldtype": "Data",
				"insert_after": "benched_from_status",
				"read_only": 1,
				"no_copy": 1,
			},
			{
				"fieldname": "signed_contract",
				"label": "Signed Contract",
				"fieldtype": "Attach",
				"insert_after": "booked_slot_time",
				"no_copy": 1,
			},
			{
				"fieldname": "reconsidered_from",
				"label": "Reconsidered From Application",
				"fieldtype": "Data",
				"insert_after": "benched_from_stage",
				"read_only": 1,
				"no_copy": 1,
			},
		],
		"Job Opening": [
			{
				"fieldname": "st_section_automation",
				"label": "HR Automation Settings",
				"fieldtype": "Section Break",
				"insert_after": "status",
			},
			{
				"fieldname": "interview_duration_mins",
				"label": "Interview Duration (Mins)",
				"fieldtype": "Int",
				"default": "45",
				"insert_after": "st_section_automation",
			},
			{
				"fieldname": "default_interviewer",
				"label": "Default Interviewer",
				"fieldtype": "Link",
				"options": "User",
				"insert_after": "interview_duration_mins",
			},
		],
		# Written by st_automation/payroll only; payroll/guards.py refuses any other change.
		"Payroll Entry": [
			{
				"fieldname": "st_managed",
				"label": "Managed by HR Operations",
				"fieldtype": "Check",
				"insert_after": "status",
				"read_only": 1,
				"no_copy": 1,
			},
			{
				"fieldname": "st_run_type",
				"label": "Payroll Run Type",
				"fieldtype": "Select",
				"options": "\nMain\nSupplementary",
				"insert_after": "st_managed",
				"read_only": 1,
				"no_copy": 1,
			},
			{
				"fieldname": "st_original_entry",
				"label": "Original Payroll Entry",
				"fieldtype": "Link",
				"options": "Payroll Entry",
				"insert_after": "st_run_type",
				"read_only": 1,
				"no_copy": 1,
			},
		],
		"Salary Slip": [
			{
				"fieldname": "st_projected_loan",
				"label": "Projected Loan Deduction",
				"description": "Loan instalments due by the end of the period, calculated when the draft was prepared.",
				"fieldtype": "Currency",
				"options": "currency",
				"insert_after": "net_pay",
				"read_only": 1,
				"no_copy": 1,
				"print_hide": 1,
			},
		],
		"Job Offer": [
			{
				"fieldname": "st_section_offer_contract",
				"label": "StandardTouch Contract Terms",
				"fieldtype": "Section Break",
				"insert_after": "status",
			},
			{
				"fieldname": "candidate_name",
				"label": "Candidate Name",
				"fieldtype": "Data",
				"insert_after": "st_section_offer_contract",
			},
			{
				"fieldname": "training_duration",
				"label": "Training Duration",
				"fieldtype": "Data",
				"default": "6 months",
				"insert_after": "candidate_name",
			},
			{
				"fieldname": "training_stipend",
				"label": "Travel / Training Allowance",
				"fieldtype": "Data",
				"default": "INR 5,000/month",
				"insert_after": "training_duration",
			},
			{
				"fieldname": "salary_range",
				"label": "Salary Range After Training",
				"fieldtype": "Data",
				"default": "INR 10,000 - 15,000/month",
				"insert_after": "training_stipend",
			},
			{
				"fieldname": "contract_duration",
				"label": "Contract Duration",
				"fieldtype": "Data",
				"default": "24 Months + 6 months of Training",
				"insert_after": "salary_range",
			},
			{
				"fieldname": "reporting_manager",
				"label": "Reporting Manager",
				"fieldtype": "Data",
				"insert_after": "contract_duration",
			},
			{
				"fieldname": "hr_signatory_name",
				"label": "HR Signatory Name",
				"fieldtype": "Data",
				"insert_after": "reporting_manager",
			},
			{
				"fieldname": "employee",
				"label": "Employee",
				"fieldtype": "Link",
				"options": "Employee",
				"insert_after": "hr_signatory_name",
			},
			{
				"fieldname": "responsibilities_text",
				"label": "Key Responsibilities",
				"fieldtype": "Small Text",
				"insert_after": "employee",
			},
		],
	}

	try:
		create_custom_fields(custom_fields, ignore_validate=True)
		frappe.db.commit()
	except Exception as e:
		frappe.log_error(f"Error creating custom fields for st_automation: {e}", "st_automation Setup")


def setup_default_settings():
	"""Ensures safe defaults and required system configuration."""
	try:
		# Check if any company exists and set up sensible loan defaults if missing
		companies = frappe.get_all("Company", pluck="name")
		for company_name in companies:
			company_doc = frappe.get_doc("Company", company_name)
			updated = False

			# Check if loan_accrual_frequency field exists on Company
			if hasattr(company_doc, "loan_accrual_frequency") and not company_doc.loan_accrual_frequency:
				company_doc.loan_accrual_frequency = "Monthly"
				updated = True

			if updated:
				company_doc.save(ignore_permissions=True)

		frappe.db.commit()

		# Enable Salary Slips in standard Frappe Employee portal
		if frappe.db.exists("DocType", "HR Settings"):
			hr_settings = frappe.get_doc("HR Settings")
			if hasattr(hr_settings, "show_salary_slips_in_web_portal") and not hr_settings.show_salary_slips_in_web_portal:
				hr_settings.show_salary_slips_in_web_portal = 1
				hr_settings.save(ignore_permissions=True)
				frappe.db.commit()

		# Enable and publish standard Job Applicant Web Form
		if frappe.db.exists("Web Form", "job-applicant"):
			web_form = frappe.get_doc("Web Form", "job-applicant")
			if not web_form.published:
				web_form.published = 1
				web_form.save(ignore_permissions=True)
				frappe.db.commit()
		elif frappe.db.exists("Web Form", "Job Applicant"):
			web_form = frappe.get_doc("Web Form", "Job Applicant")
			if not web_form.published:
				web_form.published = 1
				web_form.save(ignore_permissions=True)
				frappe.db.commit()

	except Exception as e:
		frappe.log_error(f"Error configuring default settings: {e}", "st_automation Setup")


_RELIEVING_HTML = """
<p>Dear {{ emp_doc.employee_name }},</p>
<p>This has reference to your resignation letter dated {{ frappe.utils.formatdate(sep_doc.resignation_letter_date) }}.</p>
<p>We would like to inform you that your resignation has been accepted and you are relieved from the services of <b>{{ sep_doc.company }}</b> effective from the closing hours of {{ frappe.utils.formatdate(emp_doc.relieving_date or frappe.utils.nowdate()) }}.</p>
<p>Your full and final settlement has been processed.</p>
<p>We wish you all the best in your future endeavors.</p>
            """

_EXPERIENCE_HTML = """
<p>TO WHOMSOEVER IT MAY CONCERN</p>
<br>
<p>This is to certify that <b>{{ emp_doc.employee_name }}</b> was employed with <b>{{ sep_doc.company }}</b> as a <b>{{ sep_doc.designation }}</b> from {{ frappe.utils.formatdate(emp_doc.date_of_joining) }} to {{ frappe.utils.formatdate(emp_doc.relieving_date or frappe.utils.nowdate()) }}.</p>
<p>During their tenure with us, we found them to be professional, diligent, and hardworking.</p>
<p>We wish them success in all future assignments.</p>
            """


def setup_exit_letters():
	"""Exit Letter Template DocType, the "Exit Documents" task type and default letters.
	Created here so a clean install has them (RT3-04); idempotent."""
	if not frappe.db.exists("DocType", "Exit Letter Template"):
		frappe.get_doc({
			"doctype": "DocType",
			"name": "Exit Letter Template",
			"module": frappe.db.get_value("Module Def", {"app_name": "st_automation"}, "name") or "stautomation",
			"custom": 1,
			"naming_rule": "By fieldname",
			"autoname": "field:title",
			"fields": [
				{"fieldname": "title", "fieldtype": "Data", "label": "Title", "reqd": 1, "unique": 1},
				{"fieldname": "letter_type", "fieldtype": "Select", "label": "Letter Type", "options": "Relieving\nExperience", "reqd": 1},
				{"fieldname": "company", "fieldtype": "Link", "label": "Company", "options": "Company", "reqd": 1},
				{"fieldname": "template_html", "fieldtype": "Text Editor", "label": "Template HTML", "reqd": 1},
			],
			"permissions": [{"role": "HR Manager", "read": 1, "write": 1, "create": 1, "delete": 1}],
		}).insert(ignore_permissions=True)

	if not frappe.db.exists("Task Type", "Exit Documents"):
		frappe.get_doc({"doctype": "Task Type", "name": "Exit Documents"}).insert(ignore_permissions=True)

	for company in frappe.get_all("Company", pluck="name"):
		for label, letter_type, html in (("Relieving", "Relieving", _RELIEVING_HTML), ("Experience", "Experience", _EXPERIENCE_HTML)):
			title = f"Default {label} Letter - {company}"
			if not frappe.db.exists("Exit Letter Template", title):
				frappe.get_doc({"doctype": "Exit Letter Template", "title": title, "letter_type": letter_type,
					"company": company, "template_html": html}).insert(ignore_permissions=True)


def setup_task_share():
	"""RT3-03: assigning a Task shares it, and the HR roles have no share right on Task."""
	from frappe.permissions import add_permission, update_permission_property
	for role in ("HR Manager", "HR User"):
		add_permission("Task", role, 0)
		update_permission_property("Task", role, 0, "share", 1)


def setup_loan_read():
	"""Calculating a salary slip reads the employee's loans, and Lending checks read access to each
	loan. Read only. Runs once (install or patch), so an administrator can change it afterwards."""
	if not frappe.db.exists("DocType", "Loan"):
		return
	from frappe.permissions import add_permission
	for role in ("HR User", "HR Manager", "Payroll Manager", "Accounts Manager", "System Manager"):
		add_permission("Loan", role, 0)
