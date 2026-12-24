"""Wording of the interview emails. No database.

Run: env/bin/python -m unittest st_automation.tests.test_interview_emails -v
"""
import re
import unittest
from datetime import datetime

import frappe

from st_automation.api import recruitment as r

WHEN = datetime(2030, 2, 1, 10, 0)
URL = "https://x.example/hr-ops?token=fb_abc&interview=INT-1"


def setUpModule():
	frappe.local.flags = frappe._dict(in_test=True)


def interviewer(**kw):
	args = dict(interviewer="Shoaib Khan", candidate="QA T UK", role="ERPNext Developer", round_name="Round 1 (Initial)",
		when=WHEN, feedback_url=URL, candidate_email="c@x.com", candidate_phone="+44 7911 123456")
	args.update(kw)
	return r._interviewer_email_html(**args)


def text(html):
	return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


class TestWhen(unittest.TestCase):
	def test_unambiguous_date(self):
		self.assertEqual(r._when_text(WHEN), "Friday, 1 February 2030 at 10:00 AM")
		self.assertEqual(r._when_text(datetime(2030, 12, 25, 15, 5)), "Wednesday, 25 December 2030 at 03:05 PM".replace("03:05", "3:05"))
		self.assertEqual(r._when_text("2030-02-01 00:30:00"), "Friday, 1 February 2030 at 12:30 AM")


class TestInterviewerEmail(unittest.TestCase):
	def test_reads_like_a_person_wrote_it(self):
		h = interviewer()
		t = text(h)
		self.assertIn("Hi Shoaib,", t)
		self.assertIn("take the Round 1 (Initial) interview with QA T UK for the ERPNext Developer role", t)
		self.assertIn("Friday, 1 February 2030 at 10:00 AM", t)
		self.assertIn("c@x.com, +44 7911 123456", t)

	def test_no_banner_heading_button_or_box_styling(self):
		h = interviewer()
		for bad in ("<h1", "<h2", "border-left", "background-color", "border-radius", "display: inline-block", "Special Instructions"):
			self.assertNotIn(bad, h)

	def test_no_emoji_or_dash_flourish(self):
		t = text(interviewer())
		self.assertFalse(re.search("[\U0001F300-\U0001FAFF\u2600-\u27BF]", t))
		self.assertNotIn("\u2014", t)
		self.assertNotIn("\u2013", t)

	def test_feedback_link_and_agenda(self):
		h = interviewer(agenda="Focus on Frappe\nAsk about APIs")
		self.assertIn(f'href="{URL.replace("&", "&amp;")}">this short form</a>', h)
		self.assertNotIn(">https://", h)
		self.assertIn("HR added a note", h)
		self.assertIn("Focus on Frappe<br>Ask about APIs", h)
		self.assertNotIn("HR added a note", interviewer(agenda="   "))
		self.assertNotIn("HR added a note", interviewer(agenda=None))

	def test_user_text_is_escaped(self):
		h = interviewer(candidate="<script>x</script>", agenda="<img src=x onerror=1>", interviewer="A<b>")
		self.assertNotIn("<script>", h)
		self.assertNotIn("<img", h)
		self.assertNotIn("<b>", h)

	def test_already_escaped_names_are_not_escaped_twice(self):
		h = interviewer(candidate="Smith &amp; Sons", interviewer="O&#x27;Neil Ray")
		self.assertIn("Smith &amp; Sons", h)
		self.assertNotIn("&amp;amp;", h)
		self.assertNotIn("&amp;#x27;", h)

	def test_missing_contact_and_name(self):
		t = text(interviewer(candidate_email=None, candidate_phone=None, interviewer=""))
		self.assertNotIn("reach the candidate", t)
		self.assertIn("Hi there,", t)
		self.assertIn("c@x.com", text(interviewer(candidate_phone=None)))


class TestConfirmedEmail(unittest.TestCase):
	def test_plain_and_complete(self):
		h = r._interview_confirmed_email_html("Asha Rao", "QA Engineer", WHEN)
		t = text(h)
		self.assertIn("Hi Asha,", t)
		self.assertIn("booked for Friday, 1 February 2030 at 10:00 AM", t)
		self.assertIn("reply to this email", t)
		for bad in ("<h2", "border-left", "background-color"):
			self.assertNotIn(bad, h)


if __name__ == "__main__":
	unittest.main()
