import io
from collections import OrderedDict
from datetime import datetime

import frappe
from frappe import _
from frappe.desk.query_report import run as run_report
from frappe.query_builder import Order
from frappe.query_builder.functions import Sum
from frappe.utils import add_years, date_diff, flt, getdate, today
from frappe.utils.pdf import get_pdf

AGING_BUCKETS = [7, 30, 45, 60, 100]

PETROL = "383838"
PETROL_LIGHT = "FFFFFF"
TINT = "F4F5F6"
LINE = "E2E6E9"
LATE = "C0392B"
INK = "1F272E"
MUTED = "4C5A67"
WHITE = "FFFFFF"
NUM_FMT = "#,##0.00;[Red]-#,##0.00"
DATE_FMT = "yyyy-mm-dd"


def _check_access(customer=None):
	if frappe.session.user == "Guest":
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	# Page / Report role permissions are enforced on the Page & Reports themselves;
	# check Customer read permission (and report read permission where applicable).
	if customer:
		frappe.has_permission("Customer", doc=customer, throw=True)
	else:
		frappe.has_permission("Customer", ptype="read", throw=True)


def _get_company():
	company = frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
		"Global Defaults", "default_company"
	)
	if not company:
		frappe.throw(_("Please set a default Company."))
	return company


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def search_customers(doctype, txt, searchfield, start, page_len, filters):
	_check_access()
	txt = txt or ""
	return frappe.get_list(
		"Customer",
		or_filters=[
			["name", "like", f"%{txt}%"],
			["customer_name", "like", f"%{txt}%"],
		],
		fields=["name", "customer_name"],
		order_by="name",
		start=start,
		page_length=page_len,
		as_list=True,
	)


@frappe.whitelist()
def get_position(customer):
	_check_access(customer)
	return build_position(customer)


def build_position(customer):
	company = _get_company()
	currency = frappe.get_cached_value("Company", company, "default_currency") or "SAR"
	as_of = today()
	cutoff_date = add_years(as_of, -2)

	cust_doc = frappe.get_doc("Customer", customer)

	# Credit days from Payment Terms Template.terms[0].credit_days
	credit_days = None
	if cust_doc.payment_terms:
		ptt_terms = frappe.get_all(
			"Payment Terms Template Detail",
			filters={"parent": cust_doc.payment_terms, "parenttype": "Payment Terms Template"},
			fields=["credit_days"],
			order_by="idx asc",
			limit=1,
		)
		if ptt_terms:
			credit_days = ptt_terms[0].credit_days

	# Internal & legal credit limits for the company
	internal_limit = 0.0
	legal_limit = 0.0
	for row in cust_doc.credit_limits or []:
		if row.company == company:
			internal_limit = flt(row.credit_limit)
			legal_limit = flt(row.get("legal_credit_limit"))
			break

	# Accounts Receivable Summary report
	ar_result = run_report(
		"Accounts Receivable Summary",
		filters={
			"company": company,
			"report_date": as_of,
			"ageing_based_on": "Posting Date",
			"range": "7, 30, 45, 60, 100",
			"party_type": "Customer",
			"party": [customer],
		},
		ignore_prepared_report=True,
	)
	ar_row = _first_dict_row(ar_result.get("result") or [])
	balance = flt(ar_row.get("outstanding")) if ar_row else 0.0
	r2 = flt(ar_row.get("range2")) if ar_row else 0.0
	r3 = flt(ar_row.get("range3")) if ar_row else 0.0
	r4 = flt(ar_row.get("range4")) if ar_row else 0.0
	r5 = flt(ar_row.get("range5")) if ar_row else 0.0
	r6 = flt(ar_row.get("range6")) if ar_row else 0.0

	aging = [
		{"days": 7, "value": r2 + r3 + r4 + r5 + r6},
		{"days": 30, "value": r3 + r4 + r5 + r6},
		{"days": 45, "value": r4 + r5 + r6},
		{"days": 60, "value": r5 + r6},
		{"days": 100, "value": r6},
	]

	# Customer Credit Balance report
	cb_result = run_report(
		"Customer Credit Balance",
		filters={
			"company": company,
			"customer": customer,
		},
		ignore_prepared_report=True,
	)
	cb_row = _first_dict_row(cb_result.get("result") or [])
	remaining = flt(cb_row.get("credit_balance")) if cb_row else 0.0

	# Overdue: aging value where days == credit_days; no match -> None
	overdue = None
	if credit_days is not None:
		for bucket in aging:
			if bucket["days"] == credit_days:
				overdue = bucket["value"]
				break

	# Unbilled delivery notes
	unbilled = flt(
		frappe.db.sql(
			"""
			WITH billed AS (
			  SELECT DISTINCT sii.delivery_note
			  FROM `tabSales Invoice Item` sii
			  JOIN `tabSales Invoice` si ON si.name = sii.parent
			  WHERE si.docstatus=1 AND sii.qty>0 AND si.is_return=0 AND si.is_debit_note=0 AND si.update_stock=0
			    AND sii.delivery_note IS NOT NULL
			    AND sii.income_account IN (SELECT default_income_account FROM `tabCompany`)
			    AND si.customer=%(customer)s AND si.company=%(company)s
			)
			SELECT IFNULL(SUM(base_grand_total),0)
			FROM `tabDelivery Note`
			WHERE docstatus=1 AND is_return=0 AND status != 'Closed'
			  AND name NOT IN (SELECT delivery_note FROM billed)
			  AND customer=%(customer)s AND company=%(company)s
			""",
			{"customer": customer, "company": company},
		)[0][0]
	)

	# Pending orders: derived residual
	pending = internal_limit - (balance + unbilled + remaining) if internal_limit > 0 else 0.0

	# Invoices: unpaid OR within last 2 years
	raw_invoices = frappe.get_all(
		"Sales Invoice",
		filters={
			"docstatus": 1,
			"is_return": 0,
			"company": company,
			"customer": customer,
		},
		or_filters=[
			["outstanding_amount", ">", 0],
			["posting_date", ">=", cutoff_date],
		],
		fields=["posting_date", "name", "base_grand_total", "outstanding_amount"],
		order_by="posting_date desc, name desc",
		limit_page_length=0,
	)

	invoices = []
	inv_total = 0.0
	inv_outstanding = 0.0
	unpaid_ages = []
	for inv in raw_invoices:
		total = flt(inv.base_grand_total)
		outstanding = flt(inv.outstanding_amount)
		age = date_diff(as_of, inv.posting_date) if outstanding > 0 else None
		inv_total += total
		inv_outstanding += outstanding
		if age is not None:
			unpaid_ages.append(age)
		invoices.append(
			{
				"date": str(inv.posting_date),
				"no": inv.name,
				"total": total,
				"outstanding": outstanding,
				"age": age,
			}
		)

	avg_age = round(sum(unpaid_ages) / len(unpaid_ages), 1) if unpaid_ages else None

	# Receipts: Payment Entries received in last 2 years (summed per customer & posting_date)
	PaymentEntry = frappe.qb.DocType("Payment Entry")
	raw_receipts = (
		frappe.qb.from_(PaymentEntry)
		.select(
			PaymentEntry.party,
			PaymentEntry.posting_date,
			Sum(PaymentEntry.base_received_amount).as_("base_received_amount"),
		)
		.where(
			(PaymentEntry.docstatus == 1)
			& (PaymentEntry.party_type == "Customer")
			& (PaymentEntry.party == customer)
			& (PaymentEntry.payment_type == "Receive")
			& (PaymentEntry.company == company)
			& (PaymentEntry.posting_date >= cutoff_date)
		)
		.groupby(PaymentEntry.party, PaymentEntry.posting_date)
		.orderby(PaymentEntry.posting_date, order=Order.desc)
		.run(as_dict=True)
	)

	receipts = []
	rec_total = 0.0
	for pe in raw_receipts:
		amt = flt(pe.base_received_amount)
		rec_total += amt
		receipts.append(
			{
				"date": str(pe.posting_date),
				"amount": amt,
			}
		)

	return {
		"header": {
			"code": cust_doc.name,
			"name": cust_doc.customer_name or cust_doc.name,
			"group": cust_doc.customer_group,
			"sales_person": cust_doc.get("sales_person"),
			"date": as_of,
			"terms": cust_doc.payment_terms,
			"credit_days": credit_days,
			"currency": currency,
			"company": company,
			"disabled": int(cust_doc.disabled or 0),
			"is_frozen": int(cust_doc.is_frozen or 0),
		},
		"totals": {
			"balance": balance,
			"internal_limit": internal_limit,
			"legal_limit": legal_limit,
			"remaining": remaining,
			"overdue": overdue,
			"unbilled": unbilled,
			"pending": pending,
			"inv_total": inv_total,
			"inv_outstanding": inv_outstanding,
			"avg_age": avg_age,
			"rec_total": rec_total,
		},
		"aging": aging,
		"invoices": invoices,
		"receipts": receipts,
	}


def _first_dict_row(rows):
	for row in rows:
		if isinstance(row, dict):
			return row
	return None


def _set_safe_text(cell, value):
	text = "" if value is None else str(value)
	cell.value = text
	if text.startswith(("=", "+", "-", "@")):
		cell.data_type = "s"


def _build_excel_bytes(data):
	from openpyxl import Workbook
	from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
	from openpyxl.utils import get_column_letter

	wb = Workbook()
	ws = wb.active
	ws.title = "Credit Position"
	ws.views.sheetView[0].showGridLines = False

	h = data["header"]
	t = data["totals"]
	aging = data["aging"]
	invoices = data["invoices"]
	receipts = data["receipts"]
	currency = h.get("currency") or "SAR"
	credit_days = h.get("credit_days")

	thin_line = Side(style="thin", color=LINE)
	petrol_med = Side(style="medium", color=PETROL)
	fill_petrol = PatternFill("solid", fgColor=PETROL)
	fill_tint = PatternFill("solid", fgColor=TINT)
	fill_white = PatternFill("solid", fgColor=WHITE)
	fill_late = PatternFill("solid", fgColor=LATE)

	font_white_sm = Font(name="DejaVu Sans", size=9, color=PETROL_LIGHT, bold=True)
	font_white_md = Font(name="DejaVu Sans", size=10, color=WHITE, bold=True)
	font_white_title = Font(name="DejaVu Sans", size=15, color=WHITE, bold=True)
	font_white_bal = Font(name="DejaVu Sans", size=18, color=WHITE, bold=True)
	font_label = Font(name="DejaVu Sans", size=8, color=MUTED, bold=True)
	font_val = Font(name="DejaVu Sans", size=10, color=INK, bold=True)
	font_val_late = Font(name="DejaVu Sans", size=10, color=LATE, bold=True)
	font_section = Font(name="DejaVu Sans", size=11, color=PETROL, bold=True)
	font_th = Font(name="DejaVu Sans", size=8, color=INK, bold=True)
	font_td = Font(name="DejaVu Sans", size=9, color=INK)
	font_td_bold = Font(name="DejaVu Sans", size=9, color=INK, bold=True)
	font_td_late = Font(name="DejaVu Sans", size=9, color=LATE, bold=True)

	border_card = Border(left=thin_line, right=thin_line, top=thin_line, bottom=thin_line)
	border_th = Border(bottom=petrol_med, top=thin_line)
	border_td = Border(bottom=thin_line)
	border_total = Border(top=petrol_med, bottom=petrol_med)

	# Columns: A..E invoices, F spacer, G..I receipts (9 columns total)
	col_widths = {
		1: 14,  # A: Date / Meta
		2: 24,  # B: Invoice No
		3: 16,  # C: Total
		4: 16,  # D: Outstanding
		5: 10,  # E: Age
		6: 3,   # F: Spacer
		7: 14,  # G: Month
		8: 14,  # H: Date
		9: 16,  # I: Amount
	}
	for col_idx, width in col_widths.items():
		ws.column_dimensions[get_column_letter(col_idx)].width = width

	# Header band (rows 1..4, petrol background)
	for r in range(1, 5):
		for c in range(1, 10):
			ws.cell(row=r, column=c).fill = fill_petrol

	ws.merge_cells("A1:F1")
	_set_safe_text(ws["A1"], "Customer · العميل")
	ws["A1"].font = font_white_sm
	ws["A1"].alignment = Alignment(horizontal="left", vertical="bottom")

	ws.merge_cells("G1:I1")
	_set_safe_text(ws["G1"], f"Balance ({currency}) · الرصيد")
	ws["G1"].font = font_white_sm
	ws["G1"].alignment = Alignment(horizontal="right", vertical="bottom")

	ws.merge_cells("A2:F2")
	_set_safe_text(ws["A2"], h.get("name"))
	ws["A2"].font = font_white_title
	ws["A2"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
	ws.row_dimensions[2].height = 30

	ws.merge_cells("G2:I3")
	ws["G2"] = flt(t["balance"])
	ws["G2"].number_format = NUM_FMT
	ws["G2"].font = font_white_bal
	ws["G2"].alignment = Alignment(horizontal="right", vertical="center")

	meta_items = [
		(1, "Code · كود العميل", h.get("code")),
		(2, "Group · المجموعة", h.get("group") or "—"),
		(3, "Sales person · المندوب", h.get("sales_person") or "—"),
		(5, "Date · التاريخ", h.get("date")),
	]
	ws.row_dimensions[3].height = 15
	ws.row_dimensions[4].height = 18
	for col, label, val in meta_items:
		lc = ws.cell(row=3, column=col)
		_set_safe_text(lc, label)
		lc.font = font_white_sm
		lc.alignment = Alignment(horizontal="left", vertical="bottom")

		vc = ws.cell(row=4, column=col)
		if col == 5 and val:
			vc.value = getdate(val)
			vc.number_format = DATE_FMT
		else:
			_set_safe_text(vc, val)
		vc.font = font_white_md
		vc.alignment = Alignment(horizontal="left", vertical="top")
	ws.merge_cells("C3:D3")
	ws.merge_cells("C4:D4")
	ws.merge_cells("E3:F3")
	ws.merge_cells("E4:F4")

	# Row 5 spacer
	ws.row_dimensions[5].height = 8

	# Strip (rows 6..7)
	strip_items = [
		(1, 1, "Payment terms · شروط الدفع", h.get("terms") or "—", False, False),
		(2, 2, "Internal limit · الحد الداخلي", flt(t["internal_limit"]), True, False),
		(3, 3, "Legal limit · الحد القانوني", flt(t["legal_limit"]), True, False),
		(4, 5, "Remaining credit · الرصيد الإئتماني المتبقى", flt(t["remaining"]), True, flt(t["remaining"]) < 0),
		(6, 7, "Overdue · قيمة المتأخرات", t["overdue"], True, (t["overdue"] or 0) > 0),
		(8, 8, "Unbilled notes · أذون لم تفوتر", flt(t["unbilled"]), True, False),
		(9, 9, "Pending orders · أوامر معلقة", flt(t["pending"]), True, False),
	]
	ws.row_dimensions[6].height = 18
	ws.row_dimensions[7].height = 22
	for c1, c2, lbl, val, is_num, is_neg in strip_items:
		if c1 != c2:
			ws.merge_cells(start_row=6, start_column=c1, end_row=6, end_column=c2)
			ws.merge_cells(start_row=7, start_column=c1, end_row=7, end_column=c2)
		lc = ws.cell(row=6, column=c1)
		_set_safe_text(lc, lbl)
		lc.font = font_label
		lc.alignment = Alignment(horizontal="left", vertical="bottom", wrap_text=True)

		vc = ws.cell(row=7, column=c1)
		if is_num:
			if val is None:
				_set_safe_text(vc, "—")
			else:
				vc.value = flt(val)
				vc.number_format = NUM_FMT
			vc.alignment = Alignment(horizontal="right", vertical="center")
		else:
			_set_safe_text(vc, val)
			vc.alignment = Alignment(horizontal="left", vertical="center")
		vc.font = font_val_late if is_neg else font_val

		for r in (6, 7):
			for c in range(c1, c2 + 1):
				cell = ws.cell(row=r, column=c)
				cell.fill = fill_white
				cell.border = Border(
					left=thin_line if c == c1 else None,
					right=thin_line if c == c2 else None,
					top=thin_line if r == 6 else None,
					bottom=thin_line if r == 7 else None,
				)

	# Row 8 spacer
	ws.row_dimensions[8].height = 8

	# Aging block (row 9 title, rows 10..14 buckets)
	ws.merge_cells("A9:I9")
	_set_safe_text(ws["A9"], "Aging · أعمار الدين")
	ws["A9"].font = font_section
	ws.row_dimensions[9].height = 20

	max_bal = max(flt(t["balance"]), 1.0)
	bar_total_cols = 5  # columns B..F visual bar
	row_idx = 10
	for bucket in aging:
		is_late = credit_days is not None and bucket["days"] >= credit_days
		ws.row_dimensions[row_idx].height = 17

		lbl_cell = ws.cell(row=row_idx, column=1)
		_set_safe_text(lbl_cell, f"> {bucket['days']} days · يوم")
		lbl_cell.font = font_td_late if is_late else font_td
		lbl_cell.alignment = Alignment(horizontal="left", vertical="center")

		ratio = max(0.0, min(1.0, flt(bucket["value"]) / max_bal))
		filled_bars = int(round(ratio * bar_total_cols)) if bucket["value"] > 0 else 0
		for offset in range(bar_total_cols):
			bc = ws.cell(row=row_idx, column=2 + offset)
			bc.fill = (fill_late if is_late else fill_petrol) if offset < filled_bars else fill_tint
			bc.border = Border(top=thin_line, bottom=thin_line)

		ws.merge_cells(start_row=row_idx, start_column=7, end_row=row_idx, end_column=9)
		val_cell = ws.cell(row=row_idx, column=7)
		val_cell.value = flt(bucket["value"])
		val_cell.number_format = NUM_FMT
		val_cell.font = font_td_late if is_late else font_td_bold
		val_cell.alignment = Alignment(horizontal="right", vertical="center")
		row_idx += 1

	# Row 15 spacer
	ws.row_dimensions[15].height = 10

	# Section headers for Invoices (left A..E) and Receipts (right G..I)
	title_row = 16
	header_row = 17
	data_start = 18
	ws.row_dimensions[title_row].height = 20
	ws.row_dimensions[header_row].height = 28

	ws.merge_cells(f"A{title_row}:E{title_row}")
	_set_safe_text(ws.cell(row=title_row, column=1), "Invoices · الفواتير")
	ws.cell(row=title_row, column=1).font = font_section

	ws.merge_cells(f"G{title_row}:I{title_row}")
	_set_safe_text(ws.cell(row=title_row, column=7), "Receipts · التحصيلات")
	ws.cell(row=title_row, column=7).font = font_section

	inv_headers = [
		(1, "Date\nتاريخ الفاتورة", "left"),
		(2, "Invoice\nرقم الفاتورة", "left"),
		(3, "Total\nالمبلغ", "right"),
		(4, "Outstanding\nغير المحصل", "right"),
		(5, "Age\nالعمر", "right"),
	]
	for col, txt, align in inv_headers:
		c = ws.cell(row=header_row, column=col)
		_set_safe_text(c, txt)
		c.font = font_th
		c.fill = fill_tint
		c.border = border_th
		c.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True)

	rec_headers = [
		(7, "Month\nالشهر", "left"),
		(8, "Date\nتاريخ التحصيل", "left"),
		(9, "Amount\nالمبلغ", "right"),
	]
	for col, txt, align in rec_headers:
		c = ws.cell(row=header_row, column=col)
		_set_safe_text(c, txt)
		c.font = font_th
		c.fill = fill_tint
		c.border = border_th
		c.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True)

	# Write invoices (left)
	r = data_start
	for inv in invoices:
		c_date = ws.cell(row=r, column=1)
		c_date.value = getdate(inv["date"])
		c_date.number_format = DATE_FMT
		c_date.font = font_td
		c_date.border = border_td

		c_no = ws.cell(row=r, column=2)
		_set_safe_text(c_no, inv["no"])
		c_no.font = font_td
		c_no.border = border_td

		c_tot = ws.cell(row=r, column=3)
		c_tot.value = flt(inv["total"])
		c_tot.number_format = NUM_FMT
		c_tot.font = font_td
		c_tot.border = border_td
		c_tot.alignment = Alignment(horizontal="right")

		c_out = ws.cell(row=r, column=4)
		c_out.value = flt(inv["outstanding"])
		c_out.number_format = NUM_FMT
		c_out.font = font_td
		c_out.border = border_td
		c_out.alignment = Alignment(horizontal="right")

		c_age = ws.cell(row=r, column=5)
		c_age.value = inv["age"] if inv["age"] is not None else None
		c_age.number_format = "0"
		c_age.font = font_td
		c_age.border = border_td
		c_age.alignment = Alignment(horizontal="right")
		r += 1

	inv_end = r - 1
	inv_total_row = r
	ws.merge_cells(start_row=inv_total_row, start_column=1, end_row=inv_total_row, end_column=2)
	_set_safe_text(ws.cell(row=inv_total_row, column=1), "Grand total")
	ws.cell(row=inv_total_row, column=1).font = font_td_bold
	ws.cell(row=inv_total_row, column=1).border = border_total
	ws.cell(row=inv_total_row, column=2).border = border_total

	c_itot = ws.cell(row=inv_total_row, column=3)
	c_itot.value = f"=SUM(C{data_start}:C{inv_end})" if invoices else 0.0
	c_itot.number_format = NUM_FMT
	c_itot.font = font_td_bold
	c_itot.border = border_total
	c_itot.alignment = Alignment(horizontal="right")

	c_iout = ws.cell(row=inv_total_row, column=4)
	c_iout.value = f"=SUM(D{data_start}:D{inv_end})" if invoices else 0.0
	c_iout.number_format = NUM_FMT
	c_iout.font = font_td_bold
	c_iout.border = border_total
	c_iout.alignment = Alignment(horizontal="right")

	c_iage = ws.cell(row=inv_total_row, column=5)
	if any(inv["age"] is not None for inv in invoices):
		c_iage.value = f"=IFERROR(AVERAGE(E{data_start}:E{inv_end}),0)"
		c_iage.number_format = "0.0"
	else:
		_set_safe_text(c_iage, "—")
	c_iage.font = font_td_bold
	c_iage.border = border_total
	c_iage.alignment = Alignment(horizontal="right")

	# Group receipts by month (preserving newest-first order)
	months = OrderedDict()
	for rec in receipts:
		dt = getdate(rec["date"])
		label = datetime(dt.year, dt.month, dt.day).strftime("%b %Y")
		months.setdefault(label, []).append(rec)

	rr = data_start
	subtotal_rows = []
	for month_label, rows in months.items():
		m_start = rr
		for rec in rows:
			cm = ws.cell(row=rr, column=7)
			_set_safe_text(cm, month_label)
			cm.font = font_td
			cm.border = border_td
			cm.alignment = Alignment(horizontal="left", vertical="center")

			cd = ws.cell(row=rr, column=8)
			cd.value = getdate(rec["date"])
			cd.number_format = DATE_FMT
			cd.font = font_td
			cd.border = border_td

			ca = ws.cell(row=rr, column=9)
			ca.value = flt(rec["amount"])
			ca.number_format = NUM_FMT
			ca.font = font_td
			ca.border = border_td
			ca.alignment = Alignment(horizontal="right")
			rr += 1
		m_end = rr - 1
		if m_end > m_start:
			ws.merge_cells(start_row=m_start, start_column=7, end_row=m_end, end_column=7)

		# Month subtotal row
		ws.merge_cells(start_row=rr, start_column=7, end_row=rr, end_column=8)
		cs_lbl = ws.cell(row=rr, column=7)
		_set_safe_text(cs_lbl, f"{month_label} total")
		cs_lbl.font = font_td_bold
		cs_lbl.fill = fill_tint
		cs_lbl.border = border_td
		ws.cell(row=rr, column=8).fill = fill_tint
		ws.cell(row=rr, column=8).border = border_td

		cs_val = ws.cell(row=rr, column=9)
		cs_val.value = f"=SUM(I{m_start}:I{m_end})"
		cs_val.number_format = NUM_FMT
		cs_val.font = font_td_bold
		cs_val.fill = fill_tint
		cs_val.border = border_td
		cs_val.alignment = Alignment(horizontal="right")
		subtotal_rows.append(rr)
		rr += 1

	rec_total_row = rr
	ws.merge_cells(start_row=rec_total_row, start_column=7, end_row=rec_total_row, end_column=8)
	_set_safe_text(ws.cell(row=rec_total_row, column=7), "Grand total")
	ws.cell(row=rec_total_row, column=7).font = font_td_bold
	ws.cell(row=rec_total_row, column=7).border = border_total
	ws.cell(row=rec_total_row, column=8).border = border_total

	c_rtot = ws.cell(row=rec_total_row, column=9)
	if subtotal_rows:
		refs = ",".join(f"I{sr}" for sr in subtotal_rows)
		c_rtot.value = f"=SUM({refs})"
	else:
		c_rtot.value = 0.0
	c_rtot.number_format = NUM_FMT
	c_rtot.font = font_td_bold
	c_rtot.border = border_total
	c_rtot.alignment = Alignment(horizontal="right")

	# Page setup: A4 landscape, fit to 1 page wide, repeat table header
	ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
	ws.page_setup.paperSize = ws.PAPERSIZE_A4
	ws.sheet_properties.pageSetUpPr.fitToPage = True
	ws.page_setup.fitToWidth = 1
	ws.page_setup.fitToHeight = 0
	ws.print_title_rows = f"{header_row}:{header_row}"
	ws.print_options.horizontalCentered = True

	buf = io.BytesIO()
	wb.save(buf)
	return buf.getvalue()


@frappe.whitelist()
def export_excel(customer):
	_check_access(customer)
	data = build_position(customer)
	xlsx_bytes = _build_excel_bytes(data)
	code = data["header"]["code"]
	dt = data["header"]["date"]
	frappe.response["filename"] = f"Credit_Position_{code}_{dt}.xlsx"
	frappe.response["filecontent"] = xlsx_bytes
	frappe.response["type"] = "binary"


def _build_pdf_html(data):
	h = data["header"]
	t = data["totals"]
	max_bal = max(flt(t["balance"]), 1.0)
	aging_rows = []
	for a in data["aging"]:
		pct = max(0.0, min(100.0, flt(a["value"]) / max_bal * 100.0))
		is_late = h.get("credit_days") is not None and a["days"] >= h["credit_days"]
		aging_rows.append(
			{
				"days": a["days"],
				"value": a["value"],
				"pct": round(pct, 2),
				"is_late": is_late,
			}
		)

	return frappe.render_template(
		"ksa_customizations/ksa_customizations/page/customer_credit_position/customer_credit_position_pdf.html",
		{
			"h": h,
			"t": t,
			"aging": aging_rows,
			"invoices": data["invoices"],
		},
	)


@frappe.whitelist()
def export_pdf(customer):
	_check_access(customer)
	data = build_position(customer)
	html = _build_pdf_html(data)
	pdf_bytes = get_pdf(
		html,
		options={
			"page-size": "A4",
			"orientation": "Portrait",
			"margin-top": "10mm",
			"margin-right": "10mm",
			"margin-bottom": "10mm",
			"margin-left": "10mm",
			"encoding": "UTF-8",
		},
	)
	code = data["header"]["code"]
	dt = data["header"]["date"]
	frappe.response["filename"] = f"Credit_Position_{code}_{dt}.pdf"
	frappe.response["filecontent"] = pdf_bytes
	frappe.response["type"] = "pdf"
