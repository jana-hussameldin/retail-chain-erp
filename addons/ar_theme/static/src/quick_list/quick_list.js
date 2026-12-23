/** @odoo-module **/
// A bar of plain buttons above a list: the people using these screens have
// never used a system before, so the month and the everyday filters are buttons they can see
// rather than options hidden in the search box.
// The action's context says what the bar shows:
//   retail_quick_months -- the current / previous financial month (21st to 20th); the
//                                search view must define the filters `this_month` and
//                                `this_month_previous`, which every attendance search view does.
//                                The arrows either side step to any month:
//                                those two filters for the current and the previous month, a
//                                filter made on the spot for any other, on the field the
//                                `this_month` filter reads (or retail_quick_month_field).
//   retail_quick_filters -- names of search-view filters shown as one row of buttons, one
//                                active at a time, with "All" in front.
//   retail_quick_summary -- when one employee is picked in the search, show their month
//                                (hr.employee.retail_month_summary).
//   retail_quick_switch -- xml ids of sibling screens shown as tabs, so two lists that are
//                                one subject (permissions and errands) read as one screen; with
//                                retail_quick_switch_current naming the one on screen.
//   retail_quick_notice -- [model, method] answering {text, button, action, badges}: a
//                                strip above the bar that shows only when something waits, and a
//                                count on the status buttons named in `badges`.
//   retail_quick_filter_actions -- {filter name: action xml id}: that status button opens
//                                its own screen instead of filtering this one.
//   retail_quick_tones -- {filter name: [icon, meaning]}: the card's icon and colour, the
//                                meaning one of ok / warn / bad / info / manual (the system's
//                                palette, ar_hr/static/src/ui/palette_variables.scss).
// The buttons drive the search view's own filters, so the search box, the facets and the bar
// never disagree about what is on screen.
import { Component, onWillStart, useEffect, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { Domain } from "@web/core/domain";
import { _t } from "@web/core/l10n/translation";
import { useBus, useService } from "@web/core/utils/hooks";
import { listView } from "@web/views/list/list_view";
import { RetailMonthCard } from "../month_card/month_card";
import { ListController } from "@web/views/list/list_controller";

const { DateTime } = luxon;
const MONTH_FILTERS = ["this_month", "this_month_previous"];
// Marks the filters the arrows make, so the bar can tell which month one of them holds.
const STEP_KEY = "retailMonthOffset";
// Marks the filter a custom range makes ("from|to", ISO dates).
const CUSTOM_KEY = "retailCustomRange";

/** The financial month `offset` months from the one holding today: {start, end}. */
export function financialMonth(offset = 0) {
    const today = DateTime.local().startOf("day");
    const start = today.minus({ days: 20 }).set({ day: 21 }).plus({ months: offset });
    return { start, end: start.plus({ months: 1 }).set({ day: 20 }) };
}

export class RetailQuickBar extends Component {
    static template = "ar_theme.QuickBar";
    static components = { RetailMonthCard };
    static props = { context: { type: Object, optional: true } };

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.state = useState({ summary: null, summaryName: "", switches: [], notice: null, counts: {} });
        this.summaryKey = null;
        useBus(this.env.searchModel, "update", () => {
            this.render();
            this.loadSummary();
            this.loadCounts();
        });
        onWillStart(() => Promise.all([this.loadSummary(), this.loadSwitches(), this.loadNotice(),
                                       this.loadCounts()]));
    }

    get sm() {
        return this.env.searchModel;
    }
    get ctx() {
        return this.props.context || {};
    }
    item(name) {
        return Object.values(this.sm.searchItems).find(
            (i) => i.type === "filter" && i.name === name
        );
    }
    isActive(item) {
        return !!item && this.sm.query.some((q) => q.searchItemId === item.id);
    }

    // ------------------------------------------------------------ months
    get monthItems() {
        // A search view whose month filters carry other names says so in the context.
        const names = this.ctx.retail_quick_month_filters || MONTH_FILTERS;
        return names.map((name) => this.item(name));
    }
    get showMonths() {
        return !!this.ctx.retail_quick_months && this.monthItems.every(Boolean);
    }
    get stepItems() {
        return Object.values(this.sm.searchItems).filter((i) => i[STEP_KEY] !== undefined);
    }
    get customItems() {
        return Object.values(this.sm.searchItems).filter((i) => i[CUSTOM_KEY] !== undefined);
    }
    /** The custom range on screen, {start, end} as luxon dates, or null. */
    get customRange() {
        const item = this.customItems.find((i) => this.isActive(i));
        if (!item) {
            return null;
        }
        const [from, to] = item[CUSTOM_KEY].split("|");
        return { start: DateTime.fromISO(from), end: DateTime.fromISO(to) };
    }
    get monthField() {
        if (this.ctx.retail_quick_month_field) {
            return this.ctx.retail_quick_month_field;
        }
        const match = /\(\s*['"]([\w.]+)['"]/.exec(String(this.monthItems[0].domain || ""));
        return match ? match[1] : "date";
    }
    get activeMonth() {
        const [current, previous] = this.monthItems.map((i) => this.isActive(i));
        if (current && !previous) {
            return 0;
        }
        if (previous && !current) {
            return -1;
        }
        const stepped = this.stepItems.filter((i) => this.isActive(i));
        if (!current && !previous && stepped.length === 1) {
            return stepped[0][STEP_KEY];
        }
        return null;
    }
    get period() {
        if (this.customRange) {
            return this.customRange;
        }
        const offset = this.activeMonth;
        if (offset === null) {
            return null;
        }
        const { start, end } = financialMonth(offset);
        return { start, end };
    }
    /** The month on screen by name -- the month it ends in, as payroll names it. */
    get monthName() {
        if (this.customRange) {
            return _t("Custom period");
        }
        const period = this.period;
        return period ? period.end.toFormat("MMMM yyyy") : _t("All months");
    }
    get periodLabel() {
        const period = this.period;
        if (!period) {
            return _t("All months");
        }
        return `${period.start.toFormat("d MMMM")} ← ${period.end.toFormat("d MMMM yyyy")}`;
    }
    selectMonth(offset) {
        const [current, previous] = this.monthItems;
        const ids = [...this.monthItems, ...this.stepItems, ...this.customItems].map((i) => i.id);
        if (offset === null || offset === 0 || offset === -1) {
            const target = offset === 0 ? current : offset === -1 ? previous : null;
            this.setExclusive(ids, target && target.id);
            return;
        }
        // Any other month: a filter of its own, made once and reused when stepped back to.
        let item = this.stepItems.find((i) => i[STEP_KEY] === offset);
        if (item) {
            this.setExclusive(ids, item.id);
            return;
        }
        const { start, end } = financialMonth(offset);
        const field = this.monthField;
        this.sm.query = this.sm.query.filter((q) => !ids.includes(q.searchItemId));
        this.sm.createNewFilters([{
            description: `${start.toFormat("d MMMM")} - ${end.toFormat("d MMMM yyyy")}`,
            domain: `[("${field}", ">=", "${start.toISODate()}"), ("${field}", "<", "${end.plus({ days: 1 }).toISODate()}")]`,
            [STEP_KEY]: offset,
        }]);
    }
    /** A range of the reader's own, on the same field as the months. */
    selectCustom(from, to) {
        const ids = [...this.monthItems, ...this.stepItems, ...this.customItems].map((i) => i.id);
        const field = this.monthField;
        const end = DateTime.fromISO(to).plus({ days: 1 }).toISODate();
        this.sm.query = this.sm.query.filter((q) => !ids.includes(q.searchItemId));
        this.sm.createNewFilters([{
            description: `${DateTime.fromISO(from).toFormat("d MMMM")} - ${DateTime.fromISO(to).toFormat("d MMMM yyyy")}`,
            domain: `[("${field}", ">=", "${from}"), ("${field}", "<", "${end}")]`,
            [CUSTOM_KEY]: `${from}|${to}`,
        }]);
    }
    /** One month back (-1) or forward (+1) from the one on screen; from "all months", from now. */
    stepMonth(delta) {
        const offset = this.activeMonth;
        this.selectMonth((offset === null ? 0 : offset) + delta);
    }

    // ------------------------------------------------------------ status buttons
    get statusButtons() {
        const badges = (this.state.notice && this.state.notice.badges) || {};
        const tones = this.ctx.retail_quick_tones || {};
        return (this.ctx.retail_quick_filters || [])
            .map((name) => this.item(name))
            .filter(Boolean)
            .map((item) => ({
                id: item.id, name: item.name, label: item.description,
                active: this.isActive(item), badge: badges[item.name] || 0,
                icon: (tones[item.name] || [])[0], tone: (tones[item.name] || [])[1] || "plain",
            }));
    }
    /** The search on screen less its status button: the month, the employee, the branch, the
     * typed text and any other filter, as Odoo itself builds the list's domain. Pressing a status
     * button swaps only that filter, so this is what every button adds its own filter to. */
    get countsDomain() {
        const statusIds = (this.ctx.retail_quick_filters || [])
            .map((name) => this.item(name))
            .filter(Boolean)
            .map((item) => item.id);
        const query = this.sm.query;
        this.sm.query = query.filter((q) => !statusIds.includes(q.searchItemId));
        try {
            return this.sm._getDomain({ raw: true });
        } finally {
            this.sm.query = query;
        }
    }
    /** How many rows each status button holds in the month on screen (a
     * button that says nothing of what is behind it has to be pressed to find out) -- within the
     * search on screen, so a button counts what pressing it shows. */
    async loadCounts() {
        const names = this.ctx.retail_quick_filters || [];
        if (!names.length) {
            return;
        }
        // Each search change starts a count; only the latest may write, or a slow reply for the
        // month just left lands under the month now on screen.
        const seq = (this.countsSeq = (this.countsSeq || 0) + 1);
        let base;
        try {
            base = this.countsDomain;
        } catch {
            this.state.counts = {};
            return;
        }
        const evalContext = this.sm.domainEvalContext;
        const counts = {};
        const all = (async () => {
            counts.__all = await this.orm.searchCount(this.sm.resModel, base.toList(evalContext));
        })().catch(() => {});
        await Promise.all([all, ...names.map(async (name) => {
            const item = this.item(name);
            if (!item || !item.domain) {
                return;
            }
            try {
                const domain = Domain.and([base, new Domain(item.domain)]).toList(evalContext);
                counts[name] = await this.orm.searchCount(this.sm.resModel, domain);
            } catch {
                // A filter whose domain cannot be read here: no number rather than a wrong one.
            }
        })]);
        if (seq === this.countsSeq) {
            this.state.counts = counts;
        }
    }
    get noStatus() {
        return this.statusButtons.every((button) => !button.active);
    }
    selectStatus(id) {
        const button = this.statusButtons.find((b) => b.id === id);
        const elsewhere = button && (this.ctx.retail_quick_filter_actions || {})[button.name];
        if (elsewhere) {
            this.actionService.doAction(elsewhere);
            return;
        }
        this.setExclusive(this.statusButtons.map((b) => b.id), id);
    }

    // ------------------------------------------------------------ what waits
    async loadNotice() {
        const source = this.ctx.retail_quick_notice;
        if (!source) {
            return;
        }
        this.state.notice = await this.orm.call(source[0], source[1], []);
    }
    openNotice() {
        if (this.state.notice && this.state.notice.action) {
            this.actionService.doAction(this.state.notice.action);
        }
    }

    /** One query change and one reload, rather than a toggle per filter. */
    setExclusive(ids, id) {
        this.sm.query = this.sm.query.filter((q) => !ids.includes(q.searchItemId));
        if (id) {
            this.sm.query.push({ searchItemId: id });
        }
        this.sm._notify();
    }

    // ------------------------------------------------------------ sibling screens
    async loadSwitches() {
        const xmlids = this.ctx.retail_quick_switch || [];
        const loaded = await Promise.all(
            xmlids.map((xmlid) => this.actionService.loadAction(xmlid).catch(() => null))
        );
        this.state.switches = xmlids
            .map((xmlid, index) => loaded[index] && {
                xmlid,
                label: loaded[index].name,
                active: xmlid === this.ctx.retail_quick_switch_current,
            })
            .filter(Boolean);
    }
    openSwitch(item) {
        if (!item.active) {
            this.actionService.doAction(item.xmlid, { stackPosition: "replaceCurrentAction" });
        }
    }

    // ------------------------------------------------------------ who / where
    get scopeFacets() {
        return this.sm.facets
            .filter((facet) => facet.type === "field")
            .map((facet) => ({ title: facet.title, values: facet.values.join(" / ") }));
    }
    /** The one employee searched for: picked from the list under the name, or typed and sent
     * with Enter, which is what everybody does -- {value, label}, or {text} for the latter. */
    get pickedEmployee() {
        const picked = this.sm.query.filter((q) => {
            const item = this.sm.searchItems[q.searchItemId];
            return item && item.type === "field" && item.fieldName === "employee_id" && q.autocompleteValue;
        });
        if (picked.length !== 1) {
            return null;
        }
        const { value, label } = picked[0].autocompleteValue;
        if (typeof value === "number") {
            return { value, label };
        }
        return typeof value === "string" && value.trim() ? { text: value.trim() } : null;
    }
    /** A typed name is the person when it names exactly one of the people this user can see. */
    async resolveEmployee(picked) {
        if (!picked || picked.value) {
            return picked;
        }
        const found = await this.orm.call("hr.employee", "name_search", [], {
            name: picked.text, limit: 2,
        });
        return found.length === 1 ? { value: found[0][0], label: found[0][1] } : null;
    }
    async loadSummary() {
        // A typed name is looked up first; a newer search may finish that sooner, and the older
        // call must not then take the card back to the person or month the reader has left.
        const seq = (this.summarySeq = (this.summarySeq || 0) + 1);
        const picked = this.ctx.retail_quick_summary && this.pickedEmployee;
        const employee = picked && (await this.resolveEmployee(picked));
        if (seq !== this.summarySeq) {
            return;
        }
        const { start, end } = this.period || financialMonth(0);
        const key = employee ? `${employee.value}|${start.toISODate()}` : null;
        if (key === this.summaryKey) {
            return;
        }
        this.summaryKey = key;
        if (!employee) {
            this.state.summary = null;
            return;
        }
        const summary = await this.orm.call("hr.employee", "retail_month_summary", [
            [employee.value],
            start.toISODate(),
            end.toISODate(),
        ]);
        if (this.summaryKey === key) {
            this.state.summary = summary;
            this.state.summaryName = employee.label;
        }
    }
}

export class RetailQuickListController extends ListController {
    static template = "ar_theme.QuickListView";
    static components = { ...ListController.components, RetailQuickBar };

    setup() {
        super.setup();
        // One person picked on a list grouped by person: their days are what was asked for, so
        // their group opens instead of waiting folded under their name.
        useEffect(
            (root) => {
                const groups = root.isGrouped ? root.groups : [];
                if (this.props.context.retail_quick_summary && groups.length === 1
                        && groups[0].isFolded) {
                    groups[0].toggle();
                }
            },
            () => [this.model.root]
        );
    }
}

registry.category("views").add("retail_quick_list", {
    ...listView,
    Controller: RetailQuickListController,
});
