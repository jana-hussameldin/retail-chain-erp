import { toRaw } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { ISO_DAY, MODEL, SmartSales, number } from "./smart_sales";

// A list printed whole, every page of it, up to this many rows.
const PRINT_ROWS = 2000;
// The columns a table without a list of its own leaves off the paper: those empty in every row.
const printed = new WeakMap();

// The drill: a figure opens the rows it counted, a row the next level, down to one invoice's
// lines; the breadcrumb walks back up.

patch(SmartSales.prototype, {
    // ------------------------------------------------------------------ drill

    // A card's `kind` is its number format, not a drill: a card with neither a page nor a drill opens
    // nothing, instead of asking the server for a drill named "amount".
    open(target) {
        if (!target) {
            return;
        }
        // The rows behind it first; a page only when it is another one.
        if (target.drill) {
            this.openDrill(target.drill);
        } else if (target.page && target.page !== this.state.page) {
            this.setPage(target.page);
        }
    },

    /**
     * Opens one level of the drill over the page, or replaces the top one (`replace`, the pager).
     * One drill at a time: a double click, or a second row clicked before the first answered, would
     * stack the same level twice or put a sibling under its brother. An answer that arrives after the
     * drill was closed, walked back or left with the page is dropped.
     */
    async openDrill(drill, replace = false) {
        if (!drill || this.state.drillBusy) {
            return;
        }
        const seq = ++this.drillSeq;
        this.state.drillBusy = true;
        try {
            const result = await this.orm.call(MODEL, "drill", [drill.kind, drill.params, drill.offset || 0]);
            if (seq !== this.drillSeq || (replace && !this.state.drill.length)) {
                return;
            }
            const level = { drill, result };
            if (replace) {
                this.state.drill.splice(this.state.drill.length - 1, 1, level);
            } else {
                this.state.drill.push(level);
            }
        } finally {
            if (seq === this.drillSeq) {
                this.state.drillBusy = false;
            }
        }
    },

    forgetDrill() {
        this.drillSeq++;
        this.state.drillBusy = false;
    },

    get drillTop() {
        return this.state.drill.length ? this.state.drill[this.state.drill.length - 1] : null;
    },

    get drillDays() {
        const params = (this.drillTop && this.drillTop.drill.params) || {};
        return ISO_DAY.test(params.start || "") && ISO_DAY.test(params.end || "") ? params : null;
    },

    /**
     * «قارن بالشهر اللي فات»: the same list on the same days a month before, as the next level. A
     * whole calendar month opens the whole month before it, 1-30 September on 1-31 August, as the
     * pages compare it, never on 1-30 August.
     */
    compareDrill() {
        const days = this.drillDays;
        if (!days) {
            return;
        }
        const start = luxon.DateTime.fromISO(days.start);
        const end = luxon.DateTime.fromISO(days.end);
        const whole = start.day === 1 && end.hasSame(start, "month") && end.day === end.daysInMonth;
        const from = start.minus({ months: 1 });
        const to = whole ? from.endOf("month") : end.minus({ months: 1 });
        const { drill } = this.drillTop;
        this.openDrill({ ...drill, offset: 0, params: { ...drill.params, start: from.toISODate(), end: to.toISODate() } });
    },

    /** The file is named after the list and its days, as the reports' files are. */
    drillFileName() {
        const title = this.drillTop.result.title || "";
        const days = this.drillDays;
        const name = days ? _t("%(report)s %(start)s to %(end)s", { report: title, start: days.start, end: days.end }) : title;
        return name.replace(/[\\/:*?\u0022<>|\u200e\u200f\u2066-\u2069]/g, " ").replace(/\s+/g, " ").trim().slice(0, 150);
    },

    get drillPeriod() {
        const days = this.drillDays;
        return days ? this.readableText(_t("From %(start)s to %(end)s", { start: days.start, end: days.end })) : "";
    },

    /**
     * Paper is portrait and narrow («الريبورت بالطول بس، ولو في سطور ملهاش لازمة
     * شيلها»): a list that names what it prints (`print`) prints those columns; any other leaves off
     * the columns with nothing in them. The screen and the Excel file keep every column.
     */
    printClass(section, col) {
        if (section.print) {
            return section.print.includes(col[0]) ? "" : " gss_noprint";
        }
        const raw = toRaw(section);
        let kept = printed.get(raw);
        if (!kept) {
            const filled = (row, key) => ![null, undefined, ""].includes(row[key]) || Boolean(row.badges && row.badges[key]);
            kept = new Set(section.columns.filter((c) => section.rows.some((row) => filled(row, c[0]))).map((c) => c[0]));
            printed.set(raw, kept);
        }
        return kept.has(col[0]) || !section.rows.length ? "" : " gss_noprint";
    },

    /**
     * Every row on paper, not the page shown: a long list is read a page at a time on the screen and
     * printed whole (up to PRINT_ROWS), then shown again as it was.
     */
    async printDrill() {
        const level = this.drillTop;
        if (!level || this.state.drillPrinting) {
            return;
        }
        const { drill } = level;
        const result = toRaw(level).result;
        const seq = this.drillSeq;
        if (result.page && result.total > (result.rows || []).length) {
            this.state.drillPrinting = true;
            try {
                const rows = [];
                while (rows.length < Math.min(result.total, PRINT_ROWS)) {
                    const more = await this.orm.call(MODEL, "drill", [drill.kind, drill.params, rows.length]);
                    if (seq !== this.drillSeq || !more.rows || !more.rows.length) {
                        break;
                    }
                    rows.push(...more.rows);
                }
                if (seq !== this.drillSeq || toRaw(this.drillTop) !== toRaw(level)) {
                    return;
                }
                level.result = { ...result, rows, offset: 0, page: 0 };
                // Drawn before the paper is: the next frame shows every row.
                await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
                this.printNow();
                level.result = result;
            } finally {
                this.state.drillPrinting = false;
            }
            return;
        }
        this.printNow();
    },

    printNow() {
        const before = document.title;
        document.title = this.drillFileName();
        const restore = () => {
            document.title = before;
            window.removeEventListener("afterprint", restore);
        };
        window.addEventListener("afterprint", restore);
        document.body.classList.add("gss_printing_drill");
        try {
            window.print();
        } finally {
            document.body.classList.remove("gss_printing_drill");
        }
    },

    async excelDrill() {
        if (this.state.exporting || !this.drillTop) {
            return;
        }
        this.state.exporting = true;
        try {
            const { drill, result } = this.drillTop;
            const action = await this.orm.call(this.state.printing.model, this.state.printing.excel_drill_method, [
                drill.kind, drill.params, result.title,
            ]);
            await this.action.doAction(action);
        } finally {
            this.state.exporting = false;
        }
    },

    factClass(fact) {
        return { gss_click: Boolean(fact.drill), [`gss_fact_${fact.tone}`]: Boolean(fact.tone) };
    },

    /** A bar of the drill's chart: its share of the largest, and its margin coloured. */
    marginClass(value) {
        return typeof value !== "number" ? "" : value < 0 ? "gss_down" : "gss_up";
    },

    /**
     * The price over the drill's days as steps in a 600 x 120 box: each saved price holds until the
     * next. Right to left in Arabic, as the day-by-day columns read.
     */
    priceTrack(track) {
        const points = track.points || [];
        if (!points.length) {
            return null;
        }
        const t = (day) => luxon.DateTime.fromISO(day).toMillis();
        // The last day counts whole: a single day is drawn across the box.
        const from = t(track.start);
        const to = t(track.end) + 86400000;
        const prices = points.map((p) => p.price).concat((track.old || []).map((o) => o.price));
        const low = Math.min(...prices);
        const high = Math.max(...prices);

        const x = (day) => {
            const at = Math.max(0, Math.min(1, (t(day) - from) / (to - from))) * 580 + 10;
            return this.rtl ? 600 - at : at;
        };
        const y = (price) => (high === low ? 60 : 100 - ((price - low) / (high - low)) * 80);
        let d = `M${x(track.start).toFixed(1)},${y(points[0].price).toFixed(1)}`;
        for (const point of points.slice(1)) {
            d += ` H${x(point.day).toFixed(1)} V${y(point.price).toFixed(1)}`;
        }
        const right = this.rtl ? 10 : 590;
        d += ` H${right}`;
        const last = points[points.length - 1];
        return {
            d,
            end: { x: right, y: y(last.price), price: last.price },
            old: (track.old || []).map((o) => ({ ...o, y: y(o.price) })),
            changes: points.slice(1).map((p) => ({ x: x(p.day), y: y(p.price), price: p.price, day: p.day })),
        };
    },

    // A card with nothing to open shows how it is worked out instead: on a phone that tap is the only
    // way to read it.
    openKpi(kpi) {
        if (kpi.action) {
            this.action.doAction(kpi.action);
        } else if (kpi.page || kpi.drill) {
            this.open(kpi);
        } else if (kpi.hint) {
            this.toggleHint(kpi);
        }
    },

    toggleHint(kpi) {
        this.state.hints[kpi.key] = !this.state.hints[kpi.key];
    },

    openCell(row, column) {
        // A cell sent with a null drill is worked out from other figures (a growth, a forecast, a
        // net): it has no rows of its own, and the row's list never added up to it.
        const drills = row.drills || {};
        // A decision opens its own record (the decisions page), not a drill.
        if (row.action && !row.drill) {
            this.action.doAction(row.action);
            return;
        }
        this.openDrill(column[0] in drills ? drills[column[0]] : row.drill);
    },

    /** The values a table splits by, in the order its rows bring them. */
    filterValues(section) {
        return [...new Set(section.rows.map((row) => row[section.filter_by]).filter(Boolean))];
    },

    setRowFilter(section, value) {
        this.state.rowFilter[section.key] = value;
    },

    rowsOf(section) {
        const value = section.filter_by && this.rowFilterOf(section);
        let rows = value ? section.rows.filter((row) => row[section.filter_by] === value) : section.rows;
        const term = (this.state.cardSearch[section.key] || "").trim().toLowerCase();
        if (term && section.cards) {
            // By name or by barcode: the department's cards carry the item's code.
            rows = rows.filter((row) => String(row[section.cards.title] || "").toLowerCase().includes(term) ||
                String(row.item_code || "").includes(term));
        }
        return rows;
    },

    /** A page of a long run of cards (a department's every item): `page_size` at a time. */
    cardPageOf(section, rows) {
        const size = section.cards && section.cards.page_size;
        if (!size) {
            return { rows, from: 0, to: rows.length, total: rows.length, paged: false };
        }
        const last = Math.max(0, Math.ceil(rows.length / size) - 1);
        const page = Math.min(this.state.cardPage[section.key] || 0, last);
        const from = page * size;
        return { rows: rows.slice(from, from + size), from, to: Math.min(from + size, rows.length),
                 total: rows.length, paged: rows.length > size, first: page === 0, last: page === last };
    },

    stepCardPage(section, step) {
        this.state.cardPage[section.key] = Math.max(0, (this.state.cardPage[section.key] || 0) + step);
    },

    cardView(section) {
        return this.state.cardView[section.key] || "cards";
    },

    setCardView(section, view) {
        this.state.cardView[section.key] = view;
    },

    setCardSearch(section, term) {
        this.state.cardSearch[section.key] = term;
        this.state.cardPage[section.key] = 0;
    },

    /** A row each: the columns the paper prints, not the sixteen the owner read as noise. */
    compactSection(section) {
        const keep = section.print;
        return keep ? { ...section, columns: section.columns.filter((col) => keep.includes(col[0])) } : section;
    },

    /** An item's discounts together, the item that sold most under its price first. */
    groupsOf(section) {
        const groups = new Map();
        for (const row of this.rowsOf(section)) {
            const name = row[section.cards.title];
            if (!groups.has(name)) {
                groups.set(name, { name, rows: [] });
            }
            groups.get(name).rows.push(row);
        }
        return [...groups.values()];
    },

    closeDrill() {
        this.forgetDrill();
        this.state.drill = [];
    },

    backTo(index) {
        this.forgetDrill();
        this.state.drill.splice(index + 1);
    },

    pageDrill(step) {
        const top = this.state.drill[this.state.drill.length - 1];
        const offset = Math.max(0, (top.result.offset || 0) + step * (top.result.page || 80));
        this.openDrill({ ...top.drill, offset }, true);
    },
});
