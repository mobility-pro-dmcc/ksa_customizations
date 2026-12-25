frappe.pages["customer-credit-position"].on_page_load = function (wrapper) {
	const METHOD_BASE =
		"ksa_customizations.ksa_customizations.page.customer_credit_position.customer_credit_position";

	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Customer Credit Position"),
		single_column: true,
	});

	const $root = $('<div class="ccp"><div id="ccp-out"></div></div>').appendTo(page.body);
	const $out = $root.find("#ccp-out");

	let current_customer = null;
	let request_seq = 0;

	const f = (v) =>
		v == null
			? "—"
			: Number(v).toLocaleString("en-US", {
					minimumFractionDigits: 2,
					maximumFractionDigits: 2,
				});
	const L = (en, ar) => `<small>${en} · ${ar}</small>`;
	const esc = (s) =>
		String(s ?? "—").replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);

	function show_empty() {
		current_customer = null;
		page.clear_indicator();
		btn_excel.hide();
		btn_pdf.hide();
		btn_refresh.hide();
		$out.html(
			`<div class="empty-state">${__("Search a customer to see the credit position")}</div>`
		);
	}

	function set_customer_indicator(header) {
		if (header.disabled) {
			page.set_indicator(__("Disabled"), "red");
		} else if (header.is_frozen) {
			page.set_indicator(__("Frozen"), "orange");
		} else {
			page.clear_indicator();
		}
	}

	function render(d) {
		const h = d.header;
		const t = d.totals;
		const max = Math.max(t.balance, 1);
		const currency = h.currency || "SAR";
		const cell = (en, ar, v, c = "") => `<div>${L(en, ar)}<b class="${c}">${v}</b></div>`;

		let rec = "";
		let m = null;
		let sum = 0;
		const close = () => {
			if (m) {
				rec += `<tr class="sub"><td colspan="2">${esc(m)} total</td><td class="n">${f(sum)}</td></tr>`;
			}
		};
		(d.receipts || []).forEach((r) => {
			const dt = new Date(r.date);
			const k = dt.toLocaleString("en", {
				month: "short",
				year: "numeric",
				timeZone: "UTC",
			});
			if (k !== m) {
				close();
				m = k;
				sum = 0;
			}
			sum += Number(r.amount || 0);
			rec += `<tr><td>${esc(k)}</td><td>${esc(r.date)}</td><td class="n">${f(r.amount)}</td></tr>`;
		});
		close();

		const inv_rows = (d.invoices || [])
			.map(
				(i) =>
					`<tr><td>${esc(i.date)}</td><td><a href="/app/sales-invoice/${encodeURIComponent(
						i.no
					)}">${esc(i.no)}</a></td><td class="n">${f(i.total)}</td><td class="n">${f(
						i.outstanding
					)}</td><td class="n">${i.age ?? ""}</td></tr>`
			)
			.join("");

		const aging_rows = (d.aging || [])
			.map(
				(a) =>
					`<div class="age ${
						h.credit_days != null && a.days >= h.credit_days ? "late" : ""
					}"><span>&gt; ${a.days} days · يوم</span><div class="track"><i style="width:${Math.max(
						0,
						Math.min(100, (a.value / max) * 100)
					)}%"></i></div><b>${f(a.value)}</b></div>`
			)
			.join("");

		const meta_html = [
			["Code", "كود العميل", h.code],
			["Group", "المجموعة", h.group],
			["Sales person", "المندوب", h.sales_person],
			["Date", "التاريخ", h.date],
		]
			.map((x) => `<div><small>${x[0]} · ${x[1]}</small>${esc(x[2])}</div>`)
			.join("");

		$out.html(`
		<div class="head"><div><small>Customer · العميل</small><h1 dir="auto">${esc(h.name)}</h1><div class="meta">
		${meta_html}
		</div></div><div class="bal"><small>Balance (${esc(currency)}) · الرصيد</small><b dir="ltr">${f(t.balance)}</b></div></div>
		<div class="strip">${cell("Payment terms", "شروط الدفع", esc(h.terms))}${cell(
			"Internal limit",
			"الحد الداخلي",
			f(t.internal_limit)
		)}${cell("Legal limit", "الحد القانوني", f(t.legal_limit))}${cell(
			"Remaining credit",
			"الرصيد الإئتماني المتبقى",
			f(t.remaining),
			t.remaining < 0 ? "neg" : ""
		)}${cell(
			"Overdue",
			"قيمة المتأخرات",
			f(t.overdue),
			t.overdue > 0 ? "neg" : ""
		)}${cell("Unbilled notes", "أذون لم تفوتر", f(t.unbilled))}${cell(
			"Pending orders",
			"أوامر معلقة",
			f(t.pending)
		)}</div>
		<div class="box"><h2>Aging · أعمار الدين</h2>${aging_rows}</div>
		<div class="cols"><div class="box"><h2>Invoices · الفواتير</h2><div class="scroll"><table><thead><tr><th>${L(
			"Date",
			"تاريخ الفاتورة"
		)}</th><th>${L("Invoice", "رقم الفاتورة")}</th><th class="n">${L(
			"Total",
			"المبلغ"
		)}</th><th class="n">${L("Outstanding", "غير المحصل")}</th><th class="n">${L(
			"Age",
			"العمر"
		)}</th></tr></thead><tbody>
		${inv_rows}</tbody>
		<tfoot><tr><td colspan="2">Grand total</td><td class="n">${f(t.inv_total)}</td><td class="n">${f(
			t.inv_outstanding
		)}</td><td class="n" title="Average age of unpaid invoices">${t.avg_age ?? "—"}</td></tr></tfoot></table></div></div>
		<div class="box receipts"><h2>Receipts · التحصيلات</h2><div class="scroll"><table><thead><tr><th>${L(
			"Month",
			"الشهر"
		)}</th><th>${L("Date", "تاريخ التحصيل")}</th><th class="n">${L(
			"Amount",
			"المبلغ"
		)}</th></tr></thead><tbody>${rec}</tbody><tfoot><tr><td colspan="2">Grand total</td><td class="n">${f(
			t.rec_total
		)}</td></tr></tfoot></table></div></div></div>`);
	}

	function load_customer(customer) {
		if (!customer) {
			show_empty();
			return;
		}
		const seq = ++request_seq;
		current_customer = customer;
		frappe.call({
			method: `${METHOD_BASE}.get_position`,
			args: { customer },
			freeze: true,
			freeze_message: __("Loading credit position..."),
			callback(r) {
				if (seq !== request_seq) return;
				if (!r.message) {
					show_empty();
					return;
				}
				set_customer_indicator(r.message.header);
				render(r.message);
				btn_excel.show();
				btn_pdf.show();
				btn_refresh.show();
			},
			error() {
				if (seq !== request_seq) return;
				show_empty();
			},
		});
	}

	function export_file(method, new_tab = false) {
		if (!current_customer) return;
		const url = `/api/method/${METHOD_BASE}.${method}?customer=${encodeURIComponent(
			current_customer
		)}`;
		if (new_tab) {
			window.open(url, "_blank", "noopener");
		} else {
			window.location.href = url;
		}
	}

	const btn_excel = page.add_inner_button(__("Export Excel"), () =>
		export_file("export_excel")
	);
	const btn_pdf = page.add_inner_button(__("Export PDF"), () =>
		export_file("export_pdf", true)
	);
	const btn_refresh = page.add_inner_button(__("Refresh"), () =>
		load_customer(customer_field.get_value())
	);

	const customer_field = page.add_field({
		fieldname: "customer",
		label: __("Customer"),
		fieldtype: "Link",
		options: "Customer",
		get_query: () => ({
			query: `${METHOD_BASE}.search_customers`,
		}),
		change() {
			const val = customer_field.get_value();
			if (val && val === current_customer) return;
			load_customer(val);
		},
	});

	// Open the dropdown on focus before typing
	if (customer_field.$input) {
		customer_field.$input.on("focus", function () {
			if (customer_field.awesomplete && !customer_field.$input.val()) {
				customer_field.awesomplete.minChars = 0;
				customer_field.$input.trigger("input");
			}
		});
	}

	show_empty();

	function check_initial_customer() {
		const route_cust =
			(frappe.route_options && frappe.route_options.customer) ||
			frappe.utils.get_url_arg("customer");
		if (frappe.route_options && frappe.route_options.customer) {
			delete frappe.route_options.customer;
		}
		if (route_cust && route_cust !== customer_field.get_value()) {
			customer_field.set_value(route_cust);
		}
	}

	wrapper.check_initial_customer = check_initial_customer;
	check_initial_customer();
};

frappe.pages["customer-credit-position"].on_page_show = function (wrapper) {
	if (wrapper.check_initial_customer) {
		wrapper.check_initial_customer();
	}
};
