# Copyright (c) 2026, Mobility Pro DMCC and contributors
# For license information, please see license.txt

import frappe
from frappe import _

def _parse_multiselect(val):
    if not val:
        return []
    if isinstance(val, str):
        val = val.strip()
        if not val:
            return []
        if val.startswith("["):
            try:
                parsed = frappe.parse_json(val)
                if isinstance(parsed, list):
                    return [str(v).strip() for v in parsed if str(v).strip()]
            except Exception:
                pass
        return [v.strip() for v in val.split(",") if v.strip()]
    return [str(v).strip() for v in val if str(v).strip()]


def execute(filters=None):
    if not filters:
        filters = {}

    # --- Default values ---
    filters.setdefault("to_date", frappe.utils.today())
    filters.setdefault("warehouse", [])
    filters.setdefault("brand", [])
    filters.setdefault("production_year", [])
    filters.setdefault("minimum_qty", 1)

    warehouse_list = _parse_multiselect(filters.get("warehouse"))
    if not warehouse_list:
        frappe.throw(_("Warehouse is mandatory"))

    # --- Parameters for query ---
    conditions = []
    params = {
        "to_date": filters["to_date"],
        "warehouse": warehouse_list,
        "minimum_qty": int(filters.get("minimum_qty") or 0),
    }

    brand_list = _parse_multiselect(filters.get("brand"))
    if brand_list:
        conditions.append("sleb.brand IN %(brand)s")
        params["brand"] = brand_list

    py_list = _parse_multiselect(filters.get("production_year"))
    if py_list:
        conditions.append("sleb.production_year IN %(production_year)s")
        params["production_year"] = py_list

    brand_condition = " AND ".join(conditions) if conditions else "1=1"

    # --- Query ---
    query = f"""
    WITH
    sle_balance AS (
        SELECT sle.item_code, sle.production_year,
        i.item_name, i.brand, i.country_of_origin AS origin,
        i.tire_size, i.ply_rating, ts.sorting_code,
        SUM(sle.actual_qty) AS actual_qty
        FROM `tabStock Ledger Entry` sle
        INNER JOIN `tabItem` i ON sle.item_code = i.name
        LEFT JOIN `tabTire Size` ts ON i.tire_size = ts.name
        WHERE sle.is_cancelled = 0
        AND sle.warehouse IN %(warehouse)s
        AND sle.posting_date <= %(to_date)s
        GROUP BY sle.item_code, sle.production_year
        HAVING SUM(sle.actual_qty) >= %(minimum_qty)s
    ),
    sle_receipt AS (
        SELECT posting_date, item_code, production_year,
            SUM(actual_qty) AS actual_qty
        FROM `tabStock Ledger Entry`
        WHERE is_cancelled = 0
          AND actual_qty > 0 AND voucher_type NOT IN ('Delivery Note', 'Sales Invoice')
          AND posting_date <= %(to_date)s
        GROUP BY item_code, posting_date, production_year
    ),
    sle_receipt_rt AS (
        SELECT sler.posting_date, sler.item_code, sler.production_year, sler.actual_qty AS receipt_qty, sleb.actual_qty AS balance_qty,
            SUM(sler.actual_qty) OVER (PARTITION BY sler.item_code, sler.production_year ORDER BY sler.posting_date DESC) AS rt_receipt_qty
        FROM sle_receipt sler
        INNER JOIN sle_balance sleb ON sler.item_code = sleb.item_code AND sler.production_year = sleb.production_year
        GROUP BY sler.item_code, sler.production_year, sler.posting_date
        ORDER BY sler.item_code, sler.production_year, sler.posting_date DESC
    ),
    ageing_calculation AS (
        SELECT posting_date, item_code, production_year,
            IF(balance_qty<=0, 0,
               IF(balance_qty>=rt_receipt_qty,receipt_qty,
                  IF(receipt_qty-(rt_receipt_qty-balance_qty)>0,receipt_qty-(rt_receipt_qty-balance_qty),0)
               )
            ) AS os_qty,
            IF(
               IF(balance_qty<=0,0,
                  IF(balance_qty>=rt_receipt_qty,receipt_qty,
                     IF(receipt_qty-(rt_receipt_qty-balance_qty)>0,receipt_qty-(rt_receipt_qty-balance_qty),0)
                  )
               ),
            DATEDIFF(%(to_date)s, posting_date) + 1, 0) AS age
        FROM sle_receipt_rt
        WHERE IF(balance_qty<=0,0,
                 IF(balance_qty>=rt_receipt_qty,receipt_qty,
                    IF(receipt_qty-(rt_receipt_qty-balance_qty)>0,receipt_qty-(rt_receipt_qty-balance_qty),0)
                 )
              ) > 0
    ),
    ageing_tab AS (
        SELECT item_code, production_year,
            SUM(os_qty * age) / SUM(os_qty) AS avg_age,
            SUM(os_qty) AS balance_qty
        FROM ageing_calculation
        GROUP BY item_code, production_year
    ),
    item_price AS (
        SELECT item_code, price_list_rate, production_year
        FROM `tabItem Price`
        WHERE selling = 1
        AND price_list IN (
            SELECT value FROM `tabSingles`
            WHERE doctype = 'Selling Settings' AND field = 'selling_price_list'
        )
    )
    SELECT
        sleb.item_code,
        sleb.item_name,
        sleb.production_year,
        sleb.brand,
        IFNULL(sleb.actual_qty, 0) AS actual_qty,
        ip.price_list_rate,
        at.avg_age
    FROM sle_balance sleb
    LEFT JOIN item_price ip ON sleb.item_code = ip.item_code AND sleb.production_year = ip.production_year
    LEFT JOIN ageing_tab at ON sleb.item_code = at.item_code AND sleb.production_year = at.production_year
    WHERE {brand_condition}
    ORDER BY sleb.origin, sleb.brand, sleb.sorting_code, sleb.ply_rating, sleb.production_year
    """

    data = frappe.db.sql(query, params, as_dict=True)

    columns = [
        {"label": _("Item Code"), "fieldname": "item_code", "fieldtype": "Data", "width": 100},
        {"label": _("Item Name"), "fieldname": "item_name", "fieldtype": "Data", "width": 400},
        {"label": _("Brand"), "fieldname": "brand", "fieldtype": "Link", "options": "Brand", "width": 150},
        {"label": _("Production"), "fieldname": "production_year", "fieldtype": "Link", "options": "Production Year", "width": 100},
        {"label": _("Actual Balance"), "fieldname": "actual_qty", "fieldtype": "Int", "width": 140},
        {"label": _("Selling Price"), "fieldname": "price_list_rate", "fieldtype": "Currency", "width": 140},
        {"label": _("Average Age"), "fieldname": "avg_age", "fieldtype": "Int", "width": 120},
    ]

    return columns, data
