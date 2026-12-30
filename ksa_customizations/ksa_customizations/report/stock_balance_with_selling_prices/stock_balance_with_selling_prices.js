// Copyright (c) 2026, Mobility Pro DMCC and contributors
// For license information, please see license.txt

frappe.query_reports["Stock Balance with Selling Prices"] = {
	filters: [
		{
			label: "To Date",
			fieldname: "to_date",
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1
		},
		{
			label: "Warehouse",
			fieldname: "warehouse",
			fieldtype: "MultiSelectList",
			reqd: 1,
			get_data: function (txt) {
				return frappe.db.get_link_options('Warehouse', txt, { is_group: 0 });
			}
		},
		{
			label: "Minimum Balance",
			fieldname: "minimum_qty",
			fieldtype: "Int",
			default: 1
		},
		{
			label: "Brand",
			fieldname: "brand",
			fieldtype: "MultiSelectList",
			get_data: function (txt) {
				return frappe.db.get_link_options('Brand', txt);
			}
		},
		{
			label: "Production Year",
			fieldname: "production_year",
			fieldtype: "MultiSelectList",
			get_data: function (txt) {
				return frappe.db.get_link_options('Production Year', txt);
			}
		}
	]
};
