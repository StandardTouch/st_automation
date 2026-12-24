import unittest

from st_automation.api.guard import MODULE_ROLES, OPEN_TO_LOGGED_IN


class TestInterviewerAccess(unittest.TestCase):
	def test_interviewer_may_open_candidate_profile(self):
		self.assertIn("recruitment.get_applicant_details", OPEN_TO_LOGGED_IN)

	def test_other_recruitment_endpoints_stay_staff_only(self):
		for fn in ("get_applicant_emails", "get_pipeline", "record_decision", "send_offer_letter", "attach_resume"):
			self.assertNotIn(f"recruitment.{fn}", OPEN_TO_LOGGED_IN)
		self.assertNotIn("Employee", MODULE_ROLES["recruitment"])

	def test_offer_and_onboarding_endpoints_stay_staff_only(self):
		for fn in ("accept_offer", "attach_signed_contract", "remove_signed_contract", "onboard_candidate", "get_onboarding_options"):
			self.assertNotIn(f"recruitment.{fn}", OPEN_TO_LOGGED_IN)
