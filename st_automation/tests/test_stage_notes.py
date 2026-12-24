"""Stage-wise notes: parsing the comments HR actions write. Run:
env/bin/python -m unittest st_automation.tests.test_stage_notes -v
"""
import unittest

from st_automation.api import recruitment as r

P = r._parse_note_comment


class TestParseNoteComment(unittest.TestCase):
	def test_shortlist_note(self):
		self.assertEqual(P("Shortlisted by HR. Notes: strong portfolio"), {"stage": "Shortlisted", "label": "Shortlisted", "note": "strong portfolio"})

	def test_select_with_and_without_note(self):
		self.assertEqual(P("Hiring Decision: SELECTED. great fit")["note"], "great fit")
		self.assertEqual(P("Hiring Decision: SELECTED. ")["note"], "")

	def test_bench(self):
		d = P("Hiring Decision: ON BENCH / TALENT POOL. budget frozen until Q2")
		self.assertEqual((d["stage"], d["note"]), ("Talent Pool / Bench", "budget frozen until Q2"))

	def test_reject_reason_and_default(self):
		self.assertEqual(P("Hiring Decision: REJECTED. Reason: salary expectation too high")["note"], "salary expectation too high")
		self.assertEqual(P("Hiring Decision: REJECTED. Reason: Not specified")["note"], "")

	def test_reconsider(self):
		d = P("Reconsidered from Talent Pool / Bench for a new role. now fits the QA opening")
		self.assertEqual((d["stage"], d["note"]), ("Reconsidered", "now fits the QA opening"))
		self.assertEqual(P("Reconsidered from Talent Pool / Bench for a new role. ")["note"], "")

	def test_reconsider_back_to_stage(self):
		d = P("Reconsidered from Talent Pool / Bench back to Interview Completed. strong feedback")
		self.assertEqual((d["stage"], d["label"], d["note"]), ("Reconsidered", "Reconsidered: back to Interview Completed", "strong feedback"))
		self.assertEqual(P("Reconsidered from Talent Pool / Bench back to Shortlisted. ")["note"], "")

	def test_reconsider_for_new_role_copy(self):
		d = P("Reconsidered from Talent Pool / Bench for a new role. Copy HR-APP-2026-00099 created in Applied. fits the sales role. really")
		self.assertEqual((d["label"], d["note"]), ("Reconsidered for a new role", "fits the sales role. really"))
		self.assertEqual(P("Reconsidered from Talent Pool / Bench for a new role. Copy X created in Applied. ")["note"], "")

	def test_created_from_benched_application(self):
		d = P("Created from benched application HR-APP-1 (reconsidered for a new role: Sr. Dev). my note")
		self.assertEqual((d["stage"], d["label"], d["note"]), ("Applied", "Created from an earlier application", "my note"))
		self.assertEqual(P("Created from benched application HR-APP-1 (reconsidered for a new role: QA). ")["note"], "")

	def test_html_escaped_and_multiline(self):
		self.assertEqual(P("Hiring Decision: REJECTED. Reason: R&amp;D <b>lead</b> needed\nline two")["note"], "R&D <b>lead</b> needed\nline two")

	def test_note_containing_prefix_like_text(self):
		self.assertEqual(P("Hiring Decision: SELECTED. Notes: keep an eye")["note"], "Notes: keep an eye")

	def test_other_comments_ignored(self):
		for c in (None, "", "Scheduled Round 1 (Initial) for x", "Interview Feedback: [a] Rating: 4/5", "Offer letter emailed to a@b.c.",
			"Interview HR-INT-1 was cancelled.", "random hiring decision: selected."):
			self.assertIsNone(P(c), c)


if __name__ == "__main__":
	unittest.main()
