frappe.query_reports["Payroll Permission Readiness"] = {
	filters: [
		{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company" },
		{ fieldname: "user", label: __("User"), fieldtype: "Link", options: "User" },
	],
};
