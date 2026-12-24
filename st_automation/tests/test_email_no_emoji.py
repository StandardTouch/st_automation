"""Outgoing email templates must not contain emoji or pictographic symbols (professional tone).

Run: env/bin/python -m unittest st_automation.tests.test_email_no_emoji -v
"""
import pathlib
import re
import unittest

API = pathlib.Path(__file__).resolve().parents[1] / "api"
# emoji, dingbats, arrows-as-icons, misc technical; box-drawing comment rules (U+2500) are not matched
PICTOGRAPH = re.compile("[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u23FF\u2460-\u27BF\u2B00-\u2BFF\uFE0F]")
FILES = ["recruitment.py", "onboarding.py", "exit.py", "offer_letter.py", "payroll.py", "feedback.py"]


class TestEmailsHaveNoEmoji(unittest.TestCase):
	def test_no_pictographs_in_email_strings(self):
		bad = []
		for name in FILES:
			path = API / name
			if not path.exists():
				continue
			for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
				code = line.split("#", 1)[0] if line.lstrip().startswith("#") else line
				if line.lstrip().startswith("#"):
					continue
				# Skip the decorative bullet used for page layout inside the offer letter PDF.
				if "bullet-td" in line or "▪" in line:
					continue
				if PICTOGRAPH.search(code):
					bad.append(f"{name}:{no}: {line.strip()[:80]}")
		self.assertEqual(bad, [], "emoji in email/user-facing text:\n" + "\n".join(bad))


if __name__ == "__main__":
	unittest.main()
