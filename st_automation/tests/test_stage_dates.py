"""Dates under the profile's pipeline progress: _stage_dates reads existing records and leaves out what it cannot prove. Run:
env/bin/python -m unittest st_automation.tests.test_stage_dates -v
"""
import unittest
from datetime import datetime
from types import SimpleNamespace as NS
from unittest import mock

from st_automation.api import recruitment as r

T = lambda d, h=9: datetime(2026, 12, d, h, 0, 0)


def run(comments=(), interviews=(), feedback=(), fb_comments=(), offers=(), offer_comms=(), employee_created=None, created=T(1), employee="EMP-1"):
	"""Call _stage_dates with the database replaced by fixtures."""
	def get_all(doctype, filters=None, fields=None, order_by=None, limit=None, **kw):
		if doctype == "Comment":
			if filters.get("reference_doctype") == "Interview":
				rows = [{"creation": c} for c in fb_comments]
			else:
				rows = [dict(content=c[0], creation=c[1], comment_type=c[2]) for c in comments]
			if order_by and order_by.endswith("desc"):
				rows.sort(key=lambda x: x["creation"], reverse=True)
			elif order_by:
				rows.sort(key=lambda x: x["creation"])
			return [NS(**x) if "content" in x else x for x in rows][: limit or None]
		if doctype == "Interview":
			return [NS(name=n, creation=c) for n, c in sorted(interviews, key=lambda x: x[1])]  # the real query orders by creation asc
		if doctype == "Interview Feedback":
			rows = sorted(({"creation": c} for c in feedback), key=lambda x: x["creation"], reverse=True)
			return rows[: limit or None]
		if doctype == "Job Offer":
			return [NS(name=n, status=s, modified=m) for n, s, m in offers]
		if doctype == "Communication":
			mine = [c for dt, c in offer_comms if dt == filters["reference_doctype"]]
			return [{"creation": c} for c in sorted(mine)][: limit or None]
		raise AssertionError(doctype)

	def get_value(doctype, name, field=None):
		return {"Job Applicant": created, "Employee": employee_created}[doctype]

	fake = NS(get_all=get_all, db=NS(get_value=get_value))
	with mock.patch.object(r, "frappe", fake):
		return r._stage_dates("A1", employee if employee_created else None)


class TestStageDates(unittest.TestCase):
	def test_new_candidate_only_has_applied(self):
		self.assertEqual(run(), {"applied": T(1)})

	def test_full_history(self):
		d = run(
			comments=[("Stage: Shortlisted", T(2), "Info"), ("Hiring Decision: SELECTED. ok", T(10), "Comment")],
			interviews=[("I2", T(6)), ("I1", T(5))], feedback=[T(8), T(9)],
			offers=[("O1", "Accepted", T(22))], offer_comms=[("Job Offer", T(20))], employee_created=T(24),
		)
		self.assertEqual(d, {"applied": T(1), "shortlisted": T(2), "interview_scheduled": T(5), "interview_completed": T(9), "selected": T(10), "offer_sent": T(20), "offer_accepted": T(22), "hired": T(24)})

	def test_info_record_wins_over_an_older_note_style_comment(self):
		d = run(comments=[("Shortlisted by HR. Notes: strong", T(4), "Comment"), ("Stage: Shortlisted", T(3), "Info")])
		self.assertEqual(d["shortlisted"], T(3))

	def test_old_shortlist_note_is_used_when_there_is_no_info_record(self):
		self.assertEqual(run(comments=[("Shortlisted by HR. Notes: strong", T(4), "Comment")])["shortlisted"], T(4))

	def test_shortlist_with_no_record_is_left_out_not_guessed(self):
		d = run(interviews=[("I1", T(5))])
		self.assertNotIn("shortlisted", d)
		self.assertIn("interview_scheduled", d)

	def test_escaped_html_comment_still_matches(self):
		self.assertEqual(run(comments=[("&lt;b&gt;x&lt;/b&gt;", T(3), "Comment"), ("Shortlisted by HR.", T(4), "Comment")])["shortlisted"], T(4))

	def test_other_comment_types_never_count(self):
		self.assertNotIn("shortlisted", run(comments=[("Stage: Shortlisted", T(3), "Edit"), ("Shortlisted by HR.", T(4), "Label")]))

	def test_latest_selected_decision_wins(self):
		d = run(comments=[("Hiring Decision: SELECTED. a", T(5), "Comment"), ("Hiring Decision: SELECTED. b", T(12), "Comment")])
		self.assertEqual(d["selected"], T(12))

	def test_feedback_date_is_the_latest_of_both_sources(self):
		d = run(interviews=[("I1", T(5))], feedback=[T(7)], fb_comments=[T(9)])
		self.assertEqual(d["interview_completed"], T(9))
		self.assertEqual(run(interviews=[("I1", T(5))], feedback=[T(11)], fb_comments=[T(9)])["interview_completed"], T(11))

	def test_interview_without_feedback_has_no_reviewed_date(self):
		self.assertNotIn("interview_completed", run(interviews=[("I1", T(5))]))

	def test_offer_not_sent_or_accepted_gets_no_dates(self):
		d = run(offers=[("O1", "Awaiting Response", T(15))])
		self.assertNotIn("offer_sent", d)
		self.assertNotIn("offer_accepted", d)

	def test_declined_offer_has_no_accepted_date(self):
		self.assertNotIn("offer_accepted", run(offers=[("O1", "Rejected", T(15))], offer_comms=[("Job Offer", T(14))]))

	def test_offer_email_filed_on_the_candidate_counts_too(self):
		d = run(offers=[("O1", "Awaiting Response", T(15))], offer_comms=[("Job Applicant", T(18))])
		self.assertEqual(d["offer_sent"], T(18))

	def test_earliest_offer_email_wins_across_both_places(self):
		d = run(offers=[("O1", "Awaiting Response", T(15))], offer_comms=[("Job Applicant", T(18)), ("Job Offer", T(16))])
		self.assertEqual(d["offer_sent"], T(16))

	def test_no_employee_means_no_hired_date(self):
		self.assertNotIn("hired", run(offers=[("O1", "Accepted", T(15))]))


if __name__ == "__main__":
	unittest.main()
