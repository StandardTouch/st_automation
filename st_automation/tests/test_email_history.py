"""Email history helpers: MIME preview and duplicate collapsing. No database.

Run: env/bin/python -m unittest st_automation.tests.test_email_history -v
"""
import unittest
from datetime import datetime, timedelta
from email.message import EmailMessage

from unittest import mock

import frappe

from st_automation.api import recruitment as r


def setUpModule():
	frappe.local.flags = frappe._dict(in_test=True)


def mime(html=None, text=None, subject="Offer of Employment — QA", attach=None):
	m = EmailMessage()
	m["Subject"] = subject
	m["To"] = "a@x.com"
	if html is not None:
		m.set_content(text or "plain fallback")
		m.add_alternative(html, subtype="html")
	else:
		m.set_content(text or "")
	if attach:
		m.add_attachment(b"%PDF-1.4 x", maintype="application", subtype="pdf", filename=attach)
	return m.as_string()


T0 = datetime(2026, 12, 20, 10, 0, 0)


def row(subject, secs, **kw):
	d = {"name": f"n{secs}", "subject": subject, "creation": T0 + timedelta(seconds=secs)}
	d.update(kw)
	return d


class TestMimePreview(unittest.TestCase):
	def test_html_part_is_used_not_raw_mime(self):
		subj, body, names = r._mime_to_preview(mime(html="<h1>Hello</h1><p>Welcome</p>", attach="offer.pdf"))
		self.assertEqual(subj, "Offer of Employment — QA")
		self.assertIn("<h1>Hello</h1>", body)
		self.assertNotIn("Content-Type", body)
		self.assertNotIn("boundary", body)
		self.assertEqual(names, ["offer.pdf"])

	def test_plain_only_is_escaped_with_line_breaks(self):
		_, body, _ = r._mime_to_preview(mime(text="Hi <b>there</b>\nBye"))
		self.assertIn("&lt;b&gt;", body)
		self.assertIn("<br>", body)

	def test_encoded_subject_is_decoded(self):
		subj, _, _ = r._mime_to_preview(mime(html="<p>x</p>", subject="Interview — Round 2 ✓"))
		self.assertEqual(subj, "Interview — Round 2 ✓")

	def test_empty_and_garbage_do_not_return_raw_text(self):
		for raw in ("", None, "just some text with no headers"):
			_, body, names = r._mime_to_preview(raw)
			self.assertNotIn("Content-Type", body)
			self.assertEqual(names, [])


class TestDedupe(unittest.TestCase):
	def test_same_send_recorded_three_times_shows_once(self):
		rows = [row("Offer", 0, src="comm"), row("Offer", 1, src="comm2"), row("Offer", 3, src="queue")]
		self.assertEqual([x["src"] for x in r._dedupe_emails(rows)], ["comm"])

	def test_two_interview_rounds_both_kept(self):
		rows = [row("Interview Scheduled: Round 1", 0), row("Interview Scheduled: Round 2", 5)]
		self.assertEqual(len(r._dedupe_emails(rows)), 2)

	def test_same_subject_sent_again_later_is_kept(self):
		rows = [row("Offer", 0), row("Offer", 3600)]
		self.assertEqual(len(r._dedupe_emails(rows)), 2)

	def test_subject_compare_ignores_case_and_spaces(self):
		self.assertEqual(len(r._dedupe_emails([row("Offer ", 0), row("offer", 2)])), 1)

	def test_two_real_sends_half_a_minute_apart_are_both_kept(self):
		self.assertEqual(len(r._dedupe_emails([row("Offer", 0), row("Offer", 30)])), 2)

	def test_attachment_names_survive_when_communication_wins(self):
		kept = r._dedupe_emails([row("Offer", 0), row("Offer", 2, attachments=["offer.pdf"])])
		self.assertEqual(len(kept), 1)
		self.assertEqual(kept[0]["attachments"], ["offer.pdf"])

	def test_empty(self):
		self.assertEqual(r._dedupe_emails([]), [])


class TestAutomatedMessages(unittest.TestCase):
	"""A Notification (e.g. on shortlist) records its mail as an Automated Message; it must stay listed
	after Frappe purges the queue row."""

	def test_query_includes_automated_messages_and_queue_rows_still_collapse(self):
		queries = []
		comm = {"name": "c1", "subject": "Shortlisted", "recipients": "a@x.com", "content": "<p>hi</p>",
			"creation": T0, "delivery_status": "Sent", "sent_or_received": "Sent"}

		def fake_sql(query, params=None, as_dict=False):
			queries.append(query)
			return [comm] if "tabCommunication" in query else []

		fake = mock.MagicMock()
		fake.db.exists.return_value = True
		fake.db.sql.side_effect = fake_sql
		fake.get_all.return_value = []
		fake.get_doc.return_value = mock.MagicMock(email_id="a@x.com")
		with mock.patch.object(r, "frappe", fake):
			out = r._recent_applicant_emails("A1")
		self.assertIn("'Automated Message'", queries[0])
		self.assertEqual([e["subject"] for e in out], ["Shortlisted"])


class TestQueuedAttachmentNames(unittest.TestCase):
	def _names(self, raw, files):
		fake = mock.MagicMock()
		fake.db.get_value.side_effect = lambda dt, fid, f: files.get(fid)
		with mock.patch.object(r, "frappe", fake):
			return r._queued_attachment_names(raw)

	def test_fid_resolved_to_file_name(self):
		self.assertEqual(self._names('[{"fid": "a1"}, {"fid": "b2"}]', {"a1": "offer.pdf", "b2": "terms.docx"}), ["offer.pdf", "terms.docx"])

	def test_unknown_fid_and_print_format_items_skipped(self):
		self.assertEqual(self._names('[{"fid": "zz"}, {"print_format_attachment": 1}]', {}), [])

	def test_empty_and_bad_json(self):
		for raw in (None, "", "not json", "{}", "[1, 2]"):
			self.assertEqual(self._names(raw, {}), [])


if __name__ == "__main__":
	unittest.main()
