import frappe
from frappe.model.document import Document

from st_automation.payroll.extensions import in_service

OPEN = ("Excluded", "Supplementary Drafted")


class PayrollExclusion(Document):
	"""One cycle of one employee in one payroll period: excluded, and what became of it. A later
	exclusion is a new record, so nothing is overwritten. Written only by st_automation/payroll."""

	def validate(self):
		self._service_only()
		if self.reason == "Other" and not (self.remarks or "").strip():
			frappe.throw("Enter remarks when the reason is Other.")
		self.active_key = f"{self.employee}|{self.start_date}" if self.status in OPEN else None

	def on_trash(self):
		self._service_only()

	def before_rename(self, *args, **kwargs):
		self._service_only()

	def _service_only(self):
		if not in_service():
			frappe.throw("Payroll exclusions are an audit record. Use Run Payroll in HR Operations to exclude or re-include an employee.", title="Payroll Exclusion")
