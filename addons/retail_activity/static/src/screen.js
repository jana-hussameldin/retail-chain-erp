import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { RetailMonthCard } from "@ar_theme/month_card/month_card";
import { financialMonth } from "@ar_theme/quick_list/quick_list";

const { DateTime } = luxon;

// The board's own periods and wording (retail_dashboard dashboard.js), so the usage screens
// choose a period the way every other screen does.
export const PERIODS = [
    { id: "today", label: "اليوم" },
    { id: "week", label: "هذا الأسبوع" },
    { id: "month", label: "هذا الشهر" },
    { id: "previous_month", label: "الشهر الماضي" },
    { id: "custom", label: "فترة مخصصة" },
];
const TITLES = {
    today: "اليوم", week: "هذا الأسبوع", month: "هذا الشهر",
    previous_month: "الشهر الماضي", custom: "الفترة المختارة",
};
const latin = (date) => date.reconfigure({ numberingSystem: "latn" });

/**
 * What the overview and the accounts screen share: the period bar and the month card, as on
 * the main board, a refresh every 30 seconds, and opening the system's own lists for the period.
 * A screen defines fetch(filters) and the template.
 */
export class ActivityScreen extends Component {
    static components = { RetailMonthCard };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        const params = this.props.action?.params || {};
        this.periods = PERIODS;
        this.state = useState({
            data: null, loading: true,
            filters: params.filters || { period: "today", date_from: null, date_to: null },
            monthOffset: null,
        });
        onWillStart(() => this.load());
        // Once on screen: a screen left, or refused, before it is drawn is never "unmounted", and a
        // timer started earlier kept asking for it on every screen opened after.
        onMounted(() => (this.timer = setInterval(() => this.load(), 30000)));
        onWillUnmount(() => clearInterval(this.timer));
    }

    async load() {
        this.state.loading = true;
        this.state.data = await this.fetch({ ...this.state.filters });
        this.state.loading = false;
    }

    // ------------------------------------------------------------ the period, as on the board
    get periodTitle() {
        return TITLES[this.state.filters.period];
    }

    get periodRange() {
        const period = this.state.data?.period;
        if (!period) {
            return "";
        }
        const start = latin(DateTime.fromISO(period.start));
        const end = latin(DateTime.fromISO(period.end));
        return period.start === period.end
            ? start.setLocale("ar").toFormat("cccc d MMMM yyyy")
            : `${start.setLocale("ar").toFormat("d MMMM")} ← ${end.setLocale("ar").toFormat("d MMMM yyyy")}`;
    }

    get monthOffset() {
        const period = this.state.filters.period;
        if (period === "month") {
            return 0;
        }
        if (period === "previous_month") {
            return -1;
        }
        return period === "custom" ? this.state.monthOffset : null;
    }

    get monthCard() {
        const offset = this.monthOffset;
        if (offset === null) {
            if (this.state.filters.period !== "custom") {
                return null;
            }
            const { date_from: from, date_to: to } = this.state.filters;
            return {
                name: "فترة مخصصة",
                period: from && to
                    ? `${latin(DateTime.fromISO(from)).toFormat("d MMMM yyyy")} ← ${latin(DateTime.fromISO(to)).toFormat("d MMMM yyyy")}`
                    : "اختر أول يوم وآخر يوم",
                current: false, custom: true, from: from || "", to: to || "", open: !(from && to),
            };
        }
        const { start, end } = financialMonth(offset);
        return {
            name: latin(end).toFormat("MMMM yyyy"),
            period: `${latin(start).toFormat("d MMMM")} ← ${latin(end).toFormat("d MMMM yyyy")}`,
            current: offset === 0, custom: false, from: "", to: "", open: false,
        };
    }

    setPeriod(period) {
        this.state.monthOffset = null;
        this.state.filters.period = period;
        if (period !== "custom") {
            this.state.filters.date_from = null;
            this.state.filters.date_to = null;
            this.load();
        }
    }

    setCustomRange(from, to) {
        this.state.monthOffset = null;
        Object.assign(this.state.filters, { period: "custom", date_from: from, date_to: to });
        this.load();
    }

    stepMonth(delta) {
        this.selectMonth((this.monthOffset ?? 0) + delta);
    }

    selectMonth(offset) {
        if (offset === 0 || offset === -1) {
            this.setPeriod(offset === 0 ? "month" : "previous_month");
            return;
        }
        const { start, end } = financialMonth(offset);
        Object.assign(this.state.filters, {
            period: "custom", date_from: start.toISODate(), date_to: end.toISODate(),
        });
        this.state.monthOffset = offset;
        this.load();
    }

    get lastUpdated() {
        const now = this.state.data?.now;
        return now ? DateTime.fromSQL(now, { zone: "utc" }).toLocal().toFormat("HH:mm") : "";
    }

    // ------------------------------------------------------------ the lists behind a figure
    // The system's own list (quick bar, tabs, badges), narrowed to the period on screen.
    async openList(xmlid, extraDomain = [], context = {}) {
        const window = await this.orm.call("retail.activity.dashboard", "get_window",
            [{ ...this.state.filters }]);
        const action = await this.action.loadAction(xmlid);
        const field = xmlid.endsWith("action_activity_event") ? "create_date" : "date_start";
        action.domain = [[field, ">=", window.since], [field, "<", window.until], ...extraDomain];
        action.name = `${action.name} · ${this.periodTitle}`;
        this.action.doAction(action, { additionalContext: context });
    }

    // Any name on these screens opens that account: what it did, in the same period.
    openUser(id) {
        this.action.doAction({
            type: "ir.actions.client",
            tag: "retail_activity_account",
            name: "ماذا فعل",
            params: { user_id: id, filters: { ...this.state.filters } },
        });
    }

    openAccounts(filter) {
        this.action.doAction({
            type: "ir.actions.client",
            tag: "retail_activity_accounts",
            name: "حسابات النظام",
            params: { filter, filters: { ...this.state.filters } },
        });
    }
}
