import frappe


def execute():
	"""Resumes must be openable by assigned interviewers, who cannot read private files.
	Make every file referenced by Job Applicant.resume_attachment public.

	One unreadable record (File row or disk file missing) must not abort the migration:
	it is skipped and logged, and stays private."""
	urls = frappe.get_all("Job Applicant", filters={"resume_attachment": ["like", "/private/files/%"]}, pluck="resume_attachment")
	for url in set(urls):
		name = frappe.db.get_value("File", {"file_url": url}, "name")
		if not name:
			continue
		frappe.db.savepoint("resume_public")
		try:
			f = frappe.get_doc("File", name)
			f.is_private = 0
			f.save(ignore_permissions=True)  # moves the file and rewrites file_url
			frappe.db.set_value("Job Applicant", {"resume_attachment": url}, "resume_attachment", f.file_url)
		except Exception:
			frappe.db.rollback(save_point="resume_public")
			frappe.log_error(title="make_resumes_public skipped a resume", message=f"{url}\n{frappe.get_traceback()}")
