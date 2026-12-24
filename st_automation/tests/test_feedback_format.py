"""Feedback parsing/validation and agenda helpers. frappe is mocked where needed.

Run: env/bin/python -m unittest st_automation.tests.test_feedback_format -v
"""
import unittest
from unittest import mock

from st_automation.api import recruitment as r


class TestParseFeedbackComment(unittest.TestCase):
	def test_new_format_with_both_scores(self):
		fb = r._parse_feedback_comment("Feedback from a@x.com: Rating 4/5 | Pass | Tech 5/5 | Comm 3/5 | Solid candidate")
		self.assertEqual((fb["rating"], fb["result"], fb["tech_rating"], fb["comm_rating"], fb["notes"]), ("4/5", "Pass", 5, 3, "Solid candidate"))
		self.assertEqual(fb["interviewer"], "a@x.com")

	def test_legacy_format_has_no_scores(self):
		fb = r._parse_feedback_comment("Feedback from a@x.com: Rating 4/5 | Pass | good")
		self.assertEqual((fb["tech_rating"], fb["comm_rating"], fb["notes"]), (None, None, "good"))
		self.assertEqual(fb["feedback"], "Rating 4/5 - good")

	def test_only_one_score(self):
		fb = r._parse_feedback_comment("Feedback from a: Rating 2/5 | Hold | Comm 2/5 | weak")
		self.assertEqual((fb["tech_rating"], fb["comm_rating"]), (None, 2))

	def test_pipes_inside_notes_are_kept(self):
		fb = r._parse_feedback_comment("Feedback from a: Rating 3/5 | Hold | Tech 3/5 | likes A | B | C")
		self.assertEqual(fb["notes"], "likes A | B | C")

	def test_notes_that_look_like_a_score_are_not_eaten_when_no_scores_given(self):
		fb = r._parse_feedback_comment("Feedback from a: Rating 3/5 | Hold | Tech 4/5 is what he claimed")
		self.assertIsNone(fb["tech_rating"])
		self.assertEqual(fb["notes"], "Tech 4/5 is what he claimed")

	def test_conflict_explanation_split_off(self):
		fb = r._parse_feedback_comment("Feedback from a: Rating 1/5 | Strong Hire | Tech 1/5 | odd | Conflict explained: rushed the rating")
		self.assertEqual((fb["notes"], fb["conflict_explanation"]), ("odd", "rushed the rating"))

	def test_employee_id_interviewer_from_public_link(self):
		self.assertEqual(r._parse_feedback_comment("Feedback from EMP-0001: Rating 5/5 | Pass | great")["interviewer"], "EMP-0001")

	def test_not_a_feedback_comment_or_too_short(self):
		for c in (None, "", "Agenda: hello", "Feedback from a", "Feedback from a: Rating 4/5 | Pass"):
			self.assertIsNone(r._parse_feedback_comment(c))

	def test_escaped_ampersand_in_notes(self):
		self.assertEqual(r._parse_feedback_comment("Feedback from a: Rating 4/5 | Pass | R&amp;D lead")["notes"], "R&D lead")

	def test_unicode_and_newlines_in_notes(self):
		fb = r._parse_feedback_comment("Feedback from a: Rating 4/5 | Pass | Tech 4/5 | très bien ✓\nsecond line")
		self.assertEqual(fb["notes"], "très bien ✓\nsecond line")


class TestCleanScorecard(unittest.TestCase):
	def test_valid_and_defaults(self):
		self.assertEqual(r._clean_scorecard({"tech_rating": 4, "comm_rating": "3"}), {"tech_rating": 4, "comm_rating": 3})
		self.assertEqual(r._clean_scorecard({"tech_rating": 0, "comm_rating": None}), {})
		self.assertEqual(r._clean_scorecard(None), {})
		self.assertEqual(r._clean_scorecard(""), {})

	def test_json_string_accepted(self):
		self.assertEqual(r._clean_scorecard('{"tech_rating": 5}'), {"tech_rating": 5})

	def test_invalid_values_rejected(self):
		for bad in ({"tech_rating": 6}, {"comm_rating": -1}, {"tech_rating": "abc"}, {"comm_rating": "x"}, {"tech_rating": 2.5}, {"tech_rating": True}, {"tech_rating": "2.5"}):
			with self.assertRaises(ValueError):
				r._clean_scorecard(bad)
		with self.assertRaises(ValueError):
			r._clean_scorecard("{not json")

	def test_unknown_keys_ignored(self):
		self.assertEqual(r._clean_scorecard({"overall_rating": 4, "evil": "x"}), {})


class TestFitDataField(unittest.TestCase):
	def test_short_text_untouched(self):
		self.assertEqual(r._fit_data_field("Rating 4/5"), "Rating 4/5")

	def test_long_text_cut_with_ellipsis_within_limit(self):
		out = r._fit_data_field("x" * 500)
		self.assertEqual(len(out), 140)
		self.assertTrue(out.endswith("..."))

	def test_escaping_is_counted(self):
		import html
		for text in ("&" * 200, "<i>x</i>" * 60, "R&D " * 60):
			out = r._fit_data_field(text)
			self.assertLessEqual(len(html.escape(out)), 140, text[:8])

	def test_exactly_at_limit_kept(self):
		self.assertEqual(r._fit_data_field("a" * 140), "a" * 140)

	def test_empty(self):
		self.assertEqual(r._fit_data_field(""), "")


class TestInterviewAgendas(unittest.TestCase):
	def _run(self, rows, names):
		fake = mock.MagicMock()
		fake.get_all.return_value = [mock.MagicMock(reference_name=a, content=b) for a, b in rows]
		with mock.patch.object(r, "frappe", fake):
			return r._interview_agendas(names)

	def test_prefix_stripped_and_latest_wins(self):
		self.assertEqual(self._run([("I1", "Agenda: old"), ("I1", "Agenda: new  "), ("I2", "Agenda: x")], ["I1", "I2"]), {"I1": "new", "I2": "x"})

	def test_html_escaped_text_is_unescaped(self):
		self.assertEqual(self._run([("I1", "Agenda: A &amp; B &lt;c&gt; caf\u00e9")], ["I1"]), {"I1": "A & B <c> caf\u00e9"})

	def test_no_names_no_query(self):
		fake = mock.MagicMock()
		with mock.patch.object(r, "frappe", fake):
			self.assertEqual(r._interview_agendas([]), {})
		fake.get_all.assert_not_called()


if __name__ == "__main__":
	unittest.main()
