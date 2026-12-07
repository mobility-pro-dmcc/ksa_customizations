"""Apply KSA customizations (Custom Fields, Property Setters, Client Scripts,
Server Scripts) from the consolidated JSON files in ./data.

Runs once, from the `after_install` hook. To apply to a site where the app is
already installed:

    bench --site <site> execute ksa_customizations.install.install.after_install

Records are matched by name: missing ones are created, existing ones are
updated. Records whose target DocType does not exist on the site (e.g. it
belongs to an app that is not installed) are skipped and reported.
"""

import json
import os

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")

# Keys that belong to the exported document itself, not to the field definition
META_KEYS = {"doctype", "name", "owner", "creation", "modified", "modified_by", "idx", "docstatus"}


def after_install():
	summary = {}
	summary["Custom Field"] = install_custom_fields()
	summary["Property Setter"] = install_property_setters()
	summary["Client Script"] = install_documents("Client Script", "client_scripts.json", "dt")
	summary["Server Script"] = install_documents("Server Script", "server_scripts.json", "reference_doctype")
	frappe.db.commit()
	frappe.clear_cache()
	print_summary(summary)


def load(filename):
	with open(os.path.join(DATA_DIR, filename), encoding="utf-8") as f:
		return json.load(f)


def doctype_exists(doctype, cache={}):
	if doctype not in cache:
		cache[doctype] = bool(frappe.db.exists("DocType", doctype))
	return cache[doctype]


def new_result():
	return {"done": 0, "skipped": [], "failed": []}


def install_custom_fields():
	result = new_result()
	by_doctype = {}
	for row in load("custom_fields.json"):
		if not doctype_exists(row["dt"]):
			result["skipped"].append(f"{row['name']} (DocType {row['dt']} not found)")
			continue
		by_doctype.setdefault(row["dt"], []).append({k: v for k, v in row.items() if k not in META_KEYS})

	for doctype, fields in by_doctype.items():
		fields = order_by_insert_after(fields)
		try:
			create_custom_fields({doctype: fields}, update=True)
			result["done"] += len(fields)
		except Exception as e:
			frappe.db.rollback()
			result["failed"].append(f"{doctype}: {e}")
			frappe.log_error(title=f"KSA install: Custom Fields for {doctype}")
		else:
			frappe.db.commit()
	return result


def order_by_insert_after(fields):
	"""Create a field after the custom field it is inserted after, so its position resolves."""
	by_name = {f["fieldname"]: f for f in fields}
	ordered, placed = [], set()

	def place(field, visiting=()):
		name = field["fieldname"]
		if name in placed or name in visiting:
			return
		parent = by_name.get(field.get("insert_after"))
		if parent:
			place(parent, (*visiting, name))
		placed.add(name)
		ordered.append(field)

	for field in fields:
		place(field)
	return ordered


def install_property_setters():
	result = new_result()
	doctypes = set()
	for row in load("property_setters.json"):
		if not doctype_exists(row["doc_type"]):
			result["skipped"].append(f"{row['name']} (DocType {row['doc_type']} not found)")
			continue
		try:
			upsert(row)
			doctypes.add(row["doc_type"])
			result["done"] += 1
		except Exception as e:
			frappe.db.rollback()
			result["failed"].append(f"{row['name']}: {e}")
			frappe.log_error(title=f"KSA install: Property Setter {row['name']}")
		else:
			frappe.db.commit()

	for doctype in doctypes:
		frappe.clear_cache(doctype=doctype)
	return result


def install_documents(doctype, filename, target_field):
	"""Upsert Client / Server Scripts; skip those whose target DocType is missing."""
	result = new_result()
	for row in load(filename):
		target = row.get(target_field)
		if target and not doctype_exists(target):
			result["skipped"].append(f"{row['name']} (DocType {target} not found)")
			continue
		try:
			upsert(row)
			result["done"] += 1
		except Exception as e:
			frappe.db.rollback()
			result["failed"].append(f"{row['name']}: {e}")
			frappe.log_error(title=f"KSA install: {doctype} {row['name']}")
		else:
			frappe.db.commit()
	return result


def upsert(row):
	values = {k: v for k, v in row.items() if k not in META_KEYS}
	if frappe.db.exists(row["doctype"], row["name"]):
		doc = frappe.get_doc(row["doctype"], row["name"])
		doc.update(values)
		doc.save(ignore_permissions=True)
	else:
		doc = frappe.get_doc({**values, "doctype": row["doctype"], "name": row["name"]})
		doc.insert(ignore_permissions=True, set_name=row["name"])
	return doc


def print_summary(summary):
	print("\nKSA Customizations: applying customizations")
	for doctype, result in summary.items():
		print(
			f"  {doctype}: {result['done']} applied, "
			f"{len(result['skipped'])} skipped, {len(result['failed'])} failed"
		)
		for line in result["skipped"]:
			print(f"    skipped: {line}")
		for line in result["failed"]:
			print(f"    FAILED:  {line}")
