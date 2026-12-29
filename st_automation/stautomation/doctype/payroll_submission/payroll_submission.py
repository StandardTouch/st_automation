import frappe
from frappe.model.document import Document

from st_automation.payroll.extensions import in_service

ACTIVE = ("Queued", "Processing")


class PayrollSubmission(Document):
	"""One confirmed attempt to submit a Payroll Entry officially. Written only by st_automation/payroll.

	`active_key` is unique: the database refuses a second attempt for an entry that is being
	submitted or was submitted. Failed and cancelled attempts have no key and may be repeated."""

	def validate(self):
		self._service_only()
		self.active_key = self.payroll_entry if self.status in (*ACTIVE, "Completed") else None

	def on_trash(self):
		self._service_only()

	def before_rename(self, *args, **kwargs):
		self._service_only()

	def _service_only(self):
		if not in_service():
			frappe.throw("Payroll submissions are an audit record. Use Run Payroll in HR Operations.", title="Payroll Submission")
