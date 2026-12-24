"""'Rejected by us' names the person who rejected, when the decision comment says so. Run:
env/bin/python -m unittest st_automation.tests.test_rejected_by -v
"""
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from frappe import _dict

from st_automation.api import recruitment as r


def card(name, label="Rejected by us"):
	return _dict(name=name, pipeline_badges=[{"label": label, "tone": "bad"}])


def run(cards, comments=(), users=()):
	calls = []

	def get_all(doctype, filters=None, fields=None, order_by=None, **kw):
		calls.append(doctype)
		if doctype == "Comment":
			return [_dict(reference_name=n, owner=o) for n, o in comments]
		if doctype == "User":
			return [_dict(name=n, full_name=f) for n, f in users]
		raise AssertionError(doctype)

	with mock.patch.object(r, "frappe", NS(get_all=get_all)):
		r._name_the_rejecter(cards)
	return calls


class TestRejectedBy(unittest.TestCase):
	def test_names_the_person(self):
		c = [card("A")]
		run(c, comments=[("A", "hr@x.com")], users=[("hr@x.com", "Hana Rao")])
		self.assertEqual(c[0]["pipeline_badges"][0]["label"], "Rejected by Hana Rao")

	def test_newest_decision_wins(self):
		c = [card("A")]
		run(c, comments=[("A", "old@x.com"), ("A", "new@x.com")], users=[("old@x.com", "Old"), ("new@x.com", "New Person")])
		self.assertEqual(c[0]["pipeline_badges"][0]["label"], "Rejected by New Person")

	def test_falls_back_to_the_email_when_the_user_has_no_full_name(self):
		c = [card("A")]
		run(c, comments=[("A", "hr@x.com")], users=[])
		self.assertEqual(c[0]["pipeline_badges"][0]["label"], "Rejected by hr@x.com")

	def test_no_comment_keeps_the_generic_label(self):
		c = [card("A")]
		run(c)
		self.assertEqual(c[0]["pipeline_badges"][0]["label"], "Rejected by us")

	def test_guest_is_not_named(self):
		c = [card("A")]
		run(c, comments=[("A", "Guest")])
		self.assertEqual(c[0]["pipeline_badges"][0]["label"], "Rejected by us")

	def test_offer_declined_cards_and_empty_columns_cost_no_queries(self):
		self.assertEqual(run([card("A", "Offer declined")]), [])
		self.assertEqual(run([]), [])

	def test_only_the_rejected_cards_are_looked_up(self):
		c = [card("A"), card("B", "Offer declined")]
		run(c, comments=[("A", "hr@x.com"), ("B", "hr@x.com")], users=[("hr@x.com", "Hana")])
		self.assertEqual([x["pipeline_badges"][0]["label"] for x in c], ["Rejected by Hana", "Offer declined"])


if __name__ == "__main__":
	unittest.main()
