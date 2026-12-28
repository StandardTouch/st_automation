"""Central role gate for st_automation whitelisted endpoints (before_request hook).

Default-deny for HR-only modules: a new endpoint added to one of them is protected
without touching its code. Self-service endpoints are listed in OPEN_TO_LOGGED_IN.
Guest endpoints (allow_guest) are never gated here; they validate their own tokens.
"""
import re

import frappe

PREFIX = "st_automation.api."
# HR-only roles vs module-specific manager roles
HR_ROLES = {"System Manager", "HR Manager", "HR User"}

# Every endpoint in these modules is gated to its allowed roles except OPEN_TO_LOGGED_IN.
MODULE_ROLES = {
	# Accounts Manager may only read payroll; each function checks the exact action (payroll/access.py).
	"payroll": HR_ROLES | {"Payroll Manager", "Accounts Manager"},
	"salary_structure": HR_ROLES | {"Payroll Manager"},
	"recruitment": HR_ROLES | {"Recruitment Manager"},
	"offer_letter": HR_ROLES | {"Recruitment Manager"},
	"template": HR_ROLES,
	"diagnostics": HR_ROLES,
	"onboarding": HR_ROLES,
	"exit": HR_ROLES,
	"feedback": HR_ROLES,
}

# module.function endpoints any logged-in user may call (own data / guest-token flows).
OPEN_TO_LOGGED_IN = {
	# payroll: employee sees own slips (function scopes by role itself)
	"payroll.get_salary_slips_summary", "payroll.get_salary_slip_print_html",
	# recruitment: interviewers and guests
	"recruitment.get_my_interviews", "recruitment.submit_interview_feedback",
	"recruitment.get_applicant_interviews", "recruitment.get_applicant_details",
	"recruitment.get_available_slots", "recruitment.book_slot", "recruitment.submit_guest_feedback",
	"recruitment.get_active_jobs", "recruitment.submit_job_application",
	# offer letters: employee reads own contract (function scopes by role itself)
	"offer_letter.get_offer_letters", "offer_letter.get_offer_letter_detail",
	# staff feedback: any employee submits / reads own
	"feedback.get_my_feedback", "feedback.submit_feedback",
	# token-based status pages
	"onboarding.get_employee_status", "exit.get_employee_status",
}

READ_PREFIXES = ("get_", "preview_", "check_", "search_", "list_")
_PATH = re.compile(r"^/api/(?:v\d+/)?method/(.+?)/?$")


def enforce():
	"""before_request hook: 403 for non-staff on HR-only st_automation endpoints."""
	request = getattr(frappe.local, "request", None)
	if not request:
		return
	match = _PATH.match(request.path or "")
	if not match or not match.group(1).startswith(PREFIX):
		return
	parts = match.group(1)[len(PREFIX):].split(".")
	# RT3-09: only read endpoints may be called with GET; a link or image tag must never write.
	if request.method == "GET" and not parts[-1].startswith(READ_PREFIXES):
		from werkzeug.exceptions import MethodNotAllowed
		raise MethodNotAllowed(["POST"])
	if len(parts) != 2 or parts[0] not in MODULE_ROLES or ".".join(parts) in OPEN_TO_LOGGED_IN:
		return
	if frappe.session.user == "Guest":
		return  # Frappe's own allow_guest check rejects guests for non-guest functions
	if MODULE_ROLES[parts[0]] & set(frappe.get_roles()):
		return
	frappe.throw("Not permitted", frappe.PermissionError)
