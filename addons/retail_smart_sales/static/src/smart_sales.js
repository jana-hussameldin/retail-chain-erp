import { Component, onWillStart, onWillUnmount, useRef, useState } from "@odoo/owl";
import { DateTimeInput } from "@web/core/datetime/datetime_input";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

// The sales data could not be read at all (core/db.py, SalesDataUnreachable): the screen keeps the
// figures it had and asks again on its own this often.
const RETRY_MS = 5 * 60 * 1000;
// Branches are chosen one after another: the page is asked for once, this long after the last click.
const BRANCH_MS = 500;
const UNREACHABLE = "SalesDataUnreachable";

export const MODEL = "retail.smart.sales";

// The groups are the app's menus; a page shows the tabs of its own group only.
const GROUPS = {
    owner: _t("Owner"),
    sales: _t("Sales"),
    own: _t("Our products"),
    money: _t("Money"),
    stock: _t("Stock"),
    control: _t("Control and forecast"),
    market: _t("Competitor Prices"),
};

// Kinds whose cells carry a bar behind the figure, sized against the largest in their column.
export const FILLED = ["amount", "money"];

// `hidden`: opened from the «?» on every page, not from its group's tabs. `under`: shown as a tab
// of that page, not of its group. Each page stays whole -- its figures, its notes, what it prints
// -- only where it is opened moves.
export const PAGES = [
    { id: "owner", group: "owner", icon: "fa-tachometer", title: _t("Owner dashboard") },
    { id: "advisor", group: "owner", icon: "fa-lightbulb-o", title: _t("Zaki and decisions"),
      tab: _t("Zaki, the smart advisor") },
    // The best is already the owner dashboard's foot; opened from there.
    { id: "best", group: "owner", icon: "fa-trophy", title: _t("The best"), hidden: true },
    { id: "decisions", group: "owner", icon: "fa-check-square", title: _t("Decisions"), under: "advisor" },
    { id: "glossary", group: "owner", icon: "fa-book", title: _t("What every figure means"), hidden: true },
    { id: "departments", group: "sales", icon: "fa-th", title: _t("Departments in every branch") },
    { id: "hours", group: "sales", icon: "fa-clock-o", title: _t("Hours and tills") },
    { id: "items", group: "sales", icon: "fa-shopping-basket", title: _t("Items: demand, more and less") },
    { id: "spread", group: "sales", icon: "fa-random", title: _t("Branch differences") },
    { id: "basket", group: "sales", icon: "fa-shopping-cart", title: _t("Basket") },
    // Its own menu on the top bar.
    { id: "market", group: "market", icon: "fa-balance-scale", title: _t("Competitor Prices") },
    { id: "own", group: "own", icon: "fa-star", title: _t("Our products") },
    { id: "suppliers", group: "money", icon: "fa-building-o", title: _t("Suppliers and receipts"),
      tab: _t("Suppliers") },
    { id: "receipts", group: "money", icon: "fa-truck", title: _t("Receipts"), under: "suppliers" },
    { id: "profit", group: "money", icon: "fa-line-chart", title: _t("Profit and margin") },
    { id: "stock", group: "stock", icon: "fa-cubes", title: _t("Stock") },
    { id: "reorder", group: "stock", icon: "fa-refresh", title: _t("Reorder") },
    { id: "stagnant", group: "stock", icon: "fa-hourglass-half", title: _t("Stagnant stock") },
    { id: "negatives", group: "stock", icon: "fa-minus-circle", title: _t("Below zero") },
    { id: "returns", group: "control", icon: "fa-undo", title: _t("Cashiers and invoices"),
      tab: _t("Returns and cashiers") },
    { id: "loyalty", group: "control", icon: "fa-gift", title: _t("Loyalty"), under: "returns" },
    { id: "discounts", group: "control", icon: "fa-tags", title: _t("Discounts and offers") },
    { id: "odd", group: "control", icon: "fa-exclamation-triangle", title: _t("Differences and errors"),
      tab: _t("Cost errors and odd values") },
    { id: "loss", group: "control", icon: "fa-user-secret", title: _t("Till and Stock Differences"), under: "odd" },
    { id: "forecast", group: "control", icon: "fa-binoculars", title: _t("Forecast and early warning") },
    // The backup's own checks: opened from «updated from True5» on every page's band.
    { id: "match", group: "control", icon: "fa-check-square-o", title: _t("The match with True5"), hidden: true },
];

const PERIODS = [
    { id: "today", label: _t("Today") },
    { id: "yesterday", label: _t("Yesterday") },
    { id: "week", label: _t("Last 7 days") },
    { id: "month", label: _t("This month") },
    { id: "last_month", label: _t("Last month") },
    { id: "custom", label: _t("Custom") },
];

const LATN = "en-US";


// In an Arabic line the bidi algorithm moves a figure's sign to its far end: "+33%" reads "33%+",
// "-13.22" reads "13.22-" and "9.01%" mid-sentence reads "%9.01". U+2066..U+2069 keep a signed
// figure or a percentage left-to-right wherever it lands.
function isolated(text) {
    return /^[+-]|%$/.test(text) ? `⁦${text}⁩` : text;
}

export function money(value, digits = 0) {
    if (value === null || value === undefined) {
        return "—";
    }
    const options = { minimumFractionDigits: digits, maximumFractionDigits: digits };
    return isolated(Number(value).toLocaleString(LATN, options));
}

export function signed(value, digits = 1, suffix = "%") {
    if (value === null || value === undefined) {
        return "—";
    }
    const options = { minimumFractionDigits: suffix ? 0 : digits, maximumFractionDigits: digits };
    return isolated(`${value > 0 ? "+" : ""}${Number(value).toLocaleString(LATN, options)}${suffix}`);
}

// A day and a time as they are read:, not "22:56". The digits stay 0-9 (ar_hr's latin_digits); the
// year shows only when it is not this one.
export const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;
const ISO_MOMENT = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?$/;

export function readableDate(value) {
    if (typeof value !== "string" || !(ISO_DAY.test(value) || ISO_MOMENT.test(value))) {
        return null;
    }
    const moment = luxon.DateTime.fromISO(value.replace(" ", "T"));
    if (!moment.isValid) {
        return null;
    }
    const day = moment.toFormat(moment.year === luxon.DateTime.now().year ? "d MMMM" : "d MMMM yyyy");
    return ISO_DAY.test(value) ? day : `${day} · ${moment.toFormat("h:mm a")}`;
}

export function number(value, digits) {
    return isolated(Number(value).toLocaleString(LATN, { maximumFractionDigits: digits }));
}

/**
 * «المبيعات الذكية»: one action for every page, sharing the period, the branch chips and the drill.
 *
 * The server sends a page as cards and sections (table, matrix, bars, notes), and this component
 * draws any of them; a new page needs no template. Every figure carries the drill that lists what it
 * counted: clicking opens that list over the page, a row of the list opens the next level, down to
 * the lines of one invoice, and the breadcrumb walks back up.
 */
export class SmartSales extends Component {
    static template = "retail_smart_sales.SmartSales";
    static components = { DateTimeInput };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        this.periods = PERIODS;
        this.requestId = 0;
        this.drillSeq = 0;
        this.scopes = {};
        const params = this.props.action.params || {};
        this.state = useState({
            page: params.page || "owner",
            branches: [],
            unlinked: 0,
            readerName: "",
            // When the page was read and what time it is now, so "updated N min ago" counts on.
            loadedAt: Date.now(),
            now: Date.now(),
            updatedOpen: false,
            // Meeting mode: the slide on screen, -1 when closed.
            meeting: -1,
            printing: null,
            pages: null,
            sending: false,
            exporting: false,
            loading: true,
            error: null,
            // The sales data is not coming through: the card says so, over the figures still shown.
            down: false,
            downTold: null,
            data: null,
            // market_dept, market_rival: the competitor page narrowed to a department of ours and a
            // competitor.
            filters: { period: "month", date_from: null, date_to: null, branch_ids: [], market_dept: null, market_rival: null,
                       market_search: "" },
            drill: [],
            drillBusy: false,
            drillPrinting: false,
            tab: params.tab || null,
            hints: {},
            why: {},
            check: { branch_id: "", day: "", doc_no: "", amount: "", result: null, error: null },
            searchTerm: "",
            searchResults: null,
            rowFilter: {},
            cardView: {},
            cardSearch: {},
            cardPage: {},
            zaki: { show: false, title: "", text: "", spin: false, shy: false, wave: false, thinking: false, mood: null, scan: null, actions: [], steps: null, question: "", ai: false },
        });
        this.retryTimer = null;
        this.branchTimer = null;
        onWillUnmount(() => {
            clearTimeout(this.retryTimer);
            clearTimeout(this.branchTimer);
        });
        this.zakiRef = useRef("zaki");
        this.zakiSetup();
        onWillStart(async () => {
            const options = await this.orm.call(MODEL, "get_options", []);
            this.state.branches = options.branches;
            this.state.unlinked = options.unlinked;
            this.state.printing = options.printing;
            this.state.readerName = options.reader_name || "";
            // The pages this user may open (core/access.py): marketing reaches the app through its
            // root menu, whose action is the owner page, and lands on the first page it may open.
            this.state.pages = options.pages || null;
            if (this.state.pages && this.state.pages.length && !this.state.pages.includes(this.state.page)) {
                this.state.page = PAGES.find((page) => this.state.pages.includes(page.id)).id;
            }
            // A card of the review board opens its page on the days that raised it, for the whole
            // chain, with the rows behind its figure on top.
            if (params.filters) {
                Object.assign(this.state.filters, params.filters);
            } else {
                this.state.filters.branch_ids = [...(options.default_branch_ids || [])];
            }
            // Not awaited: the header and the filters show at once over the spinner, instead of a
            // blank screen until the slowest page (the advisor runs twenty) has been worked out.
            this.load();
            if (params.drill) {
                this.openDrill(params.drill);
            }
        });
    }

    // ------------------------------------------------------------------ page and filters

    get page() {
        return PAGES.find((page) => page.id === this.state.page) || PAGES[0];
    }

    get siblings() {
        const allowed = this.state.pages;
        return PAGES.filter(
            (page) => page.group === this.page.group && !page.hidden && !page.under &&
                (!allowed || allowed.includes(page.id))
        );
    }

    /** The page whose tab is lit: a page shown under another lights that one. */
    get hostPage() {
        return this.page.under || this.page.id;
    }

    /** A page and the pages shown under it, as tabs of their own under the group's. */
    get subPages() {
        const allowed = this.state.pages;
        const host = PAGES.find((page) => page.id === this.hostPage);
        const under = PAGES.filter((page) => page.under === this.hostPage && (!allowed || allowed.includes(page.id)));
        return under.length ? [host, ...under] : [];
    }

    get groupTitle() {
        return GROUPS[this.page.group];
    }

    get period() {
        return this.state.data && this.state.data.period;
    }

    /**
     * The band says only how long ago True5 was last read;
     * the last sale, the stock day and the open shifts wait behind it, a click away.
     */
    get updated() {
        const f = this.state.data && this.state.data.freshness;
        if (!f || f.synced_minutes === null || f.synced_minutes === undefined) {
            return null;
        }
        const minutes = f.synced_minutes + Math.floor((this.state.now - this.state.loadedAt) / 60000);
        let text;
        if (minutes < 1) {
            text = _t("Updated from True5 just now");
        } else if (minutes < 60) {
            text = _t("Updated from True5 %(minutes)s min ago", { minutes });
        } else if (minutes < 24 * 60) {
            text = _t("Updated from True5 %(hours)s h %(minutes)s min ago",
                      { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
        } else {
            text = _t("Updated from True5 %(days)s days ago", { days: Math.floor(minutes / (24 * 60)) });
        }
        return {
            text,
            // The agent reads True5 every four hours or so: past five, a run was missed. A branch day
            // held back leaves the figures short until True5 is corrected, so it is flagged as well.
            late: minutes > 5 * 60 || Boolean(f.held_note),
            rows: [
                { label: _t("Last update from True5"), value: f.synced_at || "—" },
                { label: _t("Last sale received"), value: f.last_sale || "—" },
                { label: _t("Stock counted up to"), value: f.stock_day || "—" },
                { label: _t("Shifts still open"), value: f.open_shifts },
            ],
            notes: [f.held_note, f.stuck_note].filter(Boolean),
        };
    }

    toggleUpdated() {
        this.state.updatedOpen = !this.state.updatedOpen;
    }

    // Meeting mode is meeting.js; this stays here, a field bound to the instance, so the listener
    // openMeeting adds is the one closeMeeting removes.
    onMeetingKey = (ev) => {
        if (this.state.meeting < 0) {
            return;
        }
        // Right to left: the left arrow is the next slide, as a page is turned in Arabic.
        if (ev.key === "Escape") {
            this.closeMeeting();
        } else if (ev.key === "ArrowLeft" || ev.key === "PageDown" || ev.key === " ") {
            this.stepMeeting(this.rtl ? 1 : -1);
        } else if (ev.key === "ArrowRight" || ev.key === "PageUp") {
            this.stepMeeting(this.rtl ? -1 : 1);
        }
    };

    /**
     * The scope sentence in pieces, each ISO date on its own: in an Arabic line the bidi algorithm
     * pulled "" apart from the word before it and read the two dates out of order. The
     * pieces join back into the server's sentence, so what the screen says is still exactly it.
     */
    scopeParts(note) {
        return (note || "").split(/(\d{4}-\d{2}-\d{2})/).filter(Boolean).map((text) => ({ text, date: /^\d{4}-\d{2}-\d{2}$/.test(text) }));
    }

    /**
     * Whether the page's figures read the chosen period. The stock pages read the newest backup,
     * reorder the last two weeks and the forecast the month to the last whole day, whatever is chosen
     * (the server's PAGE_SCOPE): there the period chips would claim days the figures never read. Until
     * a page has answered, the scope it had last time, so its chips do not flash on every visit.
     */
    get readsPeriod() {
        const data = this.state.data;
        return ((data && data.scope) || this.scopes[this.state.page] || "period") === "period";
    }

    // A merged page's tabs (core/compose.py): a section or card in no tab is under every one.
    get tabs() {
        return (this.state.data && this.state.data.tabs) || [];
    }

    inTab(item) {
        return !item.tab || item.tab === this.state.tab;
    }

    setTab(tab) {
        this.state.tab = tab;
    }

    // The definitions are one click from every page, not a page of the menu.
    get mayExplain() {
        return !this.state.pages || this.state.pages.includes("glossary");
    }

    // A page of definitions has no figures to take away.
    get readsData() {
        return this.state.page !== "glossary";
    }

    async load() {
        const requestId = ++this.requestId;
        const page = this.state.page;
        const filters = { ...this.state.filters, branch_ids: [...this.state.filters.branch_ids] };
        const key = JSON.stringify([page, filters]);
        clearTimeout(this.retryTimer);
        clearTimeout(this.branchTimer);
        this.state.loading = true;
        this.state.error = null;
        try {
            const data = await this.orm.call(MODEL, "get_page", [page, filters]);
            if (requestId === this.requestId) {
                this.scopes[page] = data.scope;
                this.state.data = data;
                this.loadedKey = key;
                this.state.down = false;
                this.state.downTold = null;
                this.state.loadedAt = this.state.now = Date.now();
                const tabs = data.tabs || [];
                if (!tabs.some((tab) => tab.id === this.state.tab)) {
                    this.state.tab = tabs.length ? tabs[0].id : null;
                }
            }
        } catch (error) {
            if (requestId === this.requestId) {
                if (((error.data && error.data.name) || "").endsWith(UNREACHABLE)) {
                    // The figures on screen stay if they are this page's, with these filters: the
                    // card says when they were read. Another page or period has nothing to show.
                    if (this.loadedKey !== key) {
                        this.state.data = null;
                    }
                    this.state.down = true;
                    this.retryTimer = setTimeout(() => this.load(), RETRY_MS);
                } else {
                    this.state.data = null;
                    this.state.error = (error.data && error.data.message) || error.message;
                }
            }
        } finally {
            if (requestId === this.requestId) {
                this.state.loading = false;
            }
        }
    }

    /** «بلّغ الأدمن»: OdooBot tells every administrator, once in half an hour however many ask. */
    async tellAdmin() {
        const told = await this.orm.call(MODEL, "report_unreachable", []);
        this.state.downTold = told ? "now" : "already";
    }

    setPage(page) {
        if (page !== this.state.page) {
            this.state.page = page;
            this.state.tab = null;
            this.state.data = null;
            this.state.hints = {};
            this.forgetDrill();
            this.state.drill = [];
            this.load();
        }
    }

    setPeriod(period) {
        this.state.filters.period = period;
        if (period === "custom" && this.period) {
            this.state.filters.date_from = this.state.filters.date_from || this.period.start;
            this.state.filters.date_to = this.state.filters.date_to || this.period.end;
        }
        this.load();
    }

    setDate(which, value) {
        if (value) {
            this.state.filters[which] = value;
            this.load();
        }
    }

    toggleBranch(branchId) {
        const chosen = this.state.filters.branch_ids;
        const at = chosen.indexOf(branchId);
        if (at === -1) {
            chosen.push(branchId);
        } else {
            chosen.splice(at, 1);
        }
        this.loadSoon();
    }

    /**
     * Load once the clicks have stopped. Every branch clicked asked for a page of its own: three
     * branches were three pages, and the server worked out the first two for nobody. The figures on
     * screen dim at once, and an answer still on its way is not drawn under the new choice.
     */
    loadSoon() {
        clearTimeout(this.branchTimer);
        this.requestId++;
        this.state.loading = true;
        this.branchTimer = setTimeout(() => this.load(), BRANCH_MS);
    }

    /** The competitor page's two choices, as the page last sent them: they stay while it reloads. */
    get marketFilters() {
        const choices = this.state.data && this.state.data.market_filters;
        if (choices) {
            this.lastMarketFilters = choices;
        }
        return this.state.page === "market" ? choices || this.lastMarketFilters || null : null;
    }

    setMarketFilter(which, value) {
        this.state.filters[which] = value || null;
        this.state.cardPage = {};
        this.state.cardSearch = {};
        this.load();
    }

    clearBranches() {
        if (this.state.filters.branch_ids.length) {
            this.state.filters.branch_ids = [];
            this.load();
        }
    }

    // ------------------------------------------------------------------ formatting

    format(value, kind) {
        if (value === null || value === undefined || value === "") {
            return "—";
        }
        switch (kind) {
            case "amount":
                return money(value, 0);
            case "money":
                return money(value, 2);
            case "signed_money":
                return signed(value, 2, "");
            case "signed_amount":
                return signed(value, 0, "");
            case "int":
                return money(value, 0);
            case "num":
                return number(value, 3);
            case "pct":
                return isolated(`${value}%`);
            case "delta":
                return signed(value);
            default:
                return readableDate(value) || String(value);
        }
    }

    /** The item code to show beside a cell, if the column is an item name and the row carries one. */
    itemCode(row, col) {
        const key = col[0];
        // 'item' -> 'item_code', 'name' -> 'item_code', 'first' -> 'first_code', 'second' -> 'second_code'.
        if (key === 'item' || key === 'name') return row.item_code || null;
        if (key === 'first') return row.first_code || null;
        if (key === 'second') return row.second_code || null;
        return null;
    }

    cell(row, column) {
        const [key, , kind] = column;
        const value = row[key];
        if ((value === null || value === undefined) && row.badges && row.badges[key]) {
            return row.badges[key];
        }
        if (kind === "qty" && value !== null && value !== undefined) {
            return `${number(value, 3)} ${row[key + "_unit"] || ""}`;
        }
        return this.format(value, kind);
    }

    cellClass(row, column) {
        const [key, , kind] = column;
        const value = row[key];
        const classes = ["gss_" + kind];
        if ((value === null || value === undefined) && row.badges && row.badges[key]) {
            classes.push("gss_badge_cell");
        } else if (["delta", "signed_money", "signed_amount"].includes(kind) && typeof value === "number") {
            classes.push(value >= 0 ? "gss_up" : "gss_down");
        }
        // A cell set against the chain's own figure (the branch scorecard): better or worse by more
        // than the page's margin.
        if (row.tones && row.tones[key]) {
            classes.push("gss_cell_" + row.tones[key]);
        }
        if (kind === "tag" && row.tags && row.tags[key]) {
            classes.push("gss_tag_" + row.tags[key]);
        }
        if (row.drills && row.drills[key]) {
            classes.push("gss_cell_link");
        } else if (row.drills && key in row.drills) {
            classes.push("gss_cell_inert");
        }
        if (this.cellTitle(row, column)) {
            classes.push("gss_cell_explained");
        }
        return classes.join(" ");
    }

    /**
     * What a figure says of itself on the pointer: a balance below zero tells how
     * it came about before it is clicked. The server writes the sentence (`row.titles`); its days are
     * read as the tables read them.
     */
    cellTitle(row, column) {
        const text = row.titles && row.titles[column[0]];
        return text ? this.readableText(text) : undefined;
    }

    /** A sentence of the server's with its days and times read as the tables read them: a time in
     * it was left on the 24-hour clock. */
    readableText(text) {
        return (text || "").replace(/\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?/g, (moment) => readableDate(moment) || moment);
    }

    sectionClass(section) {
        const zaki = section.kind === "notes" && (section.key === "advice" || section.key === "top");
        // A table or a matrix takes the whole width: half the page cut its columns off behind a
        // scroll bar.
        const wide = ["table", "matrix"].includes(section.kind);
        return `gss_span_${wide ? 12 : section.span || 12}${zaki ? " gss_card_zaki" : ""}`;
    }

    // A tag says what kind of discount it is and whether it still runs: an offer, a cashier's own
    // discount, running or over each look their own.
    tagClass(row, tag) {
        if (tag === "running") {
            return row.is_running ? "gss_tag_live" : "gss_tag_over";
        }
        if (tag === "kind") {
            return row.offer ? "gss_tag_offer" : "gss_tag_cashier";
        }
        return "";
    }

    get refreshLabel() {
        return _t("Refresh");
    }

    rowClass(row) {
        return {
            gss_click: Boolean(row.drill || row.action),
            gss_good: row.tone === "good",
            gss_bad: row.tone === "bad",
            gss_warn: row.tone === "warn",
            gss_total: Boolean(row.total_row),
        };
    }

    kpiValue(kpi) {
        return this.format(kpi.value, kpi.kind === "delta" ? "delta" : kpi.kind);
    }

    kpiClass(kpi) {
        return {
            // The page's first figure is its headline: the one block of colour on the page.
            gss_kpi_hero: Boolean(this.state.data && this.state.data.kpis[0] && this.state.data.kpis[0].key === kpi.key),
            gss_click: Boolean(kpi.drill || kpi.page),
            gss_kpi_bad: kpi.tone === "bad",
            gss_kpi_warn: kpi.tone === "warn",
            gss_kpi_good: kpi.tone === "good",
            gss_up: kpi.kind === "delta" && typeof kpi.value === "number" && kpi.value >= 0,
            gss_down: kpi.kind === "delta" && typeof kpi.value === "number" && kpi.value < 0,
            // Swept while Zaki thinks it over. One object with the rest: OWL reads an array of classes
            // as strings, so an object inside one dropped every class above.
            gss_scanning: this.state.zaki.scan === kpi.key,
        };
    }

    deltaClass(kpi) {
        const good = kpi.delta_bad ? kpi.delta < 0 : kpi.delta >= 0;
        return good ? "gss_up" : "gss_down";
    }

}

registry.category("actions").add("retail_smart_sales", SmartSales);
