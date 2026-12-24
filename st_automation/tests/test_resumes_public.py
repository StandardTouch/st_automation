"""make_resumes_public patch: converts private resumes, skips unreadable ones. frappe is mocked.

Run: env/bin/python -m unittest st_automation.tests.test_resumes_public -v
"""
import unittest
from unittest import mock

from st_automation.patches import make_resumes_public as patch


class TestMakeResumesPublic(unittest.TestCase):
	def _run(self, urls, file_names, save_side_effect=None):
		fake = mock.MagicMock()
		fake.get_all.return_value = urls
		fake.db.get_value.side_effect = lambda dt, flt, field: file_names.get(flt["file_url"])
		doc = mock.MagicMock(file_url="/files/x.pdf")
		if save_side_effect:
			doc.save.side_effect = save_side_effect
		fake.get_doc.return_value = doc
		with mock.patch.object(patch, "frappe", fake):
			patch.execute()
		return fake, doc

	def test_private_file_made_public_and_link_rewritten(self):
		fake, doc = self._run(["/private/files/a.pdf"], {"/private/files/a.pdf": "F1"})
		self.assertEqual(doc.is_private, 0)
		fake.db.set_value.assert_called_once_with("Job Applicant", {"resume_attachment": "/private/files/a.pdf"}, "resume_attachment", "/files/x.pdf")

	def test_missing_file_row_is_skipped(self):
		fake, _ = self._run(["/private/files/ghost.pdf"], {})
		fake.get_doc.assert_not_called()
		fake.db.set_value.assert_not_called()

	def test_failing_file_does_not_abort_and_is_logged(self):
		fake, _ = self._run(["/private/files/a.pdf"], {"/private/files/a.pdf": "F1"}, save_side_effect=FileNotFoundError("gone"))
		fake.db.rollback.assert_called_once_with(save_point="resume_public")
		fake.log_error.assert_called_once()
		fake.db.set_value.assert_not_called()

	def test_shared_url_converted_once(self):
		fake, _ = self._run(["/private/files/a.pdf", "/private/files/a.pdf"], {"/private/files/a.pdf": "F1"})
		self.assertEqual(fake.get_doc.call_count, 1)


if __name__ == "__main__":
	unittest.main()
