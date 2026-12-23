import { Component, onWillStart, useState } from "@odoo/owl";
import { loadBundle } from "@web/core/assets";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { AnalyticsBranchTable } from "./components/branch_table";
import { AnalyticsChartCard } from "./components/chart_card";
import { AnalyticsCoverageLine } from "./components/coverage_line";
import { AnalyticsKpiCard } from "./components/kpi_card";
import { AnalyticsRankingList } from "./components/ranking_list";
import { AnalyticsSpotlight } from "./components/spotlight";
import { formatDay } from "./format";

const { DateTime } = luxon;

const MODEL = "retail.attendance.analytics";

const PAGES = [
    {
        id: "overview",
        icon: "fa-tachometer",
        title: _t("Attendance overview"),
        description: _t("The headline figures for the period and how every branch compares."),
    },
    {
        id: "commitment",
        icon: "fa-trophy",
        title: _t("Commitment"),
        description: _t("The branches and the people who keep to the attendance rules, best "
                        + "first, to reward them."),
    },
    {
        id: "punches",
        icon: "fa-hand-pointer-o",
        title: _t("Punch analytics"),
        description: _t("What the terminals sent, whether each scan found its employee, and when people scan."),
    },
    {
        id: "attendance",
        icon: "fa-calendar-check-o",
        title: _t("Attendance and deductions"),
        description: _t("Lateness, early departures, forgotten punches and what the policy deducted for them."),
    },
    {
        id: "overtime",
        icon: "fa-clock-o",
        title: _t("Overtime analytics"),
        description: _t("Overtime hours and pay: approved, still waiting for a signature, and refused."),
    },
    {
        id: "shifts",
        icon: "fa-calendar",
        title: _t("Shift analytics"),
        description: _t("Who is on the roster, which shifts they work, and who worked without one."),
    },
    {
        id: "leave",
        icon: "fa-plane",
        title: _t("Leave analytics"),
        description: _t("Requests filed, awaiting approval, approved or refused. No balance yet: "
                        + "this counts requests, never a day against an allowance."),
    },
    {
        id: "people",
        icon: "fa-users",
        title: _t("Turnover"),
        description: _t("Who left, when and why."),
    },
    {
        id: "recruitment",
        icon: "fa-user-plus",
        title: _t("Recruitment"),
        description: _t("Applications received, where they stand, and the places still to fill."),
    },
];

const PERIODS = [
    { id: "today", label: _t("Today") },
    { id: "week", label: _t("Last 7 days") },
    { id: "month", label: _t("This month") },
    { id: "previous_month", label: _t("Previous month") },
    { id: "quarter", label: _t("Last 90 days") },
    { id: "custom", label: _t("Custom") },
];

/**
 * The five Analytics pages. One component, because the pages share everything but the figures:
 * the filters, the cards, the chart grid, and the rule that every figure opens its records.
 */
export class AttendanceAnalytics extends Component {
    static template = "retail_attendance_analytics.Analytics";
    static components = {
        AnalyticsKpiCard,
        AnalyticsChartCard,
        AnalyticsCoverageLine,
        AnalyticsRankingList,
        AnalyticsSpotlight,
        AnalyticsBranchTable,
    };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.periods = PERIODS;
        this.requestId = 0;

        const params = this.props.action.params || {};
        this.state = useState({
            page: params.page || "overview",
            branches: [],
            loading: true,
            failed: false,
            data: null,
            fetchedAt: null,
            filters: { period: "month", date_from: null, date_to: null, branch_ids: [] },
        });

        onWillStart(async () => {
            const [options] = await Promise.all([
                this.orm.call(MODEL, "get_filter_options", []),
                loadBundle("web.chartjs_lib"),
            ]);
            this.state.branches = options.branches;
            if (!options.pages.includes(this.state.page)) {
                this.state.page = "overview";
            }
            await this.load();
        });
    }

    get page() {
        return PAGES.find((page) => page.id === this.state.page);
    }

    /**
     * Only the newest request may write to the page. Clicking three branch chips quickly sends
     * three requests, and the slowest one answering last would otherwise leave figures on screen
     * for a selection nobody has any more.
     */
    async load() {
        const requestId = ++this.requestId;
        this.state.loading = true;
        try {
            const data = await this.orm.call(MODEL, "get_page_data", [
                this.state.page,
                { ...this.state.filters, branch_ids: [...this.state.filters.branch_ids] },
            ]);
            if (requestId === this.requestId) {
                this.state.data = data;
                this.state.fetchedAt = DateTime.now();
                this.state.failed = false;
            }
        } catch (error) {
            // A first load that failed left the skeletons up for ever; now the page says so and
            // offers to try again, and figures already shown stay up marked as older.
            if (requestId === this.requestId) {
                this.state.failed = true;
            }
            console.warn("Retail analytics: figures did not load", error);
        } finally {
            if (requestId === this.requestId) {
                this.state.loading = false;
            }
        }
    }

    // ------------------------------------------------------------------ labels

    range(from, to) {
        return from === to
            ? formatDay(from, "d MMM yyyy")
            : `${formatDay(from, "d MMM")} - ${formatDay(to, "d MMM yyyy")}`;
    }

    get periodLabel() {
        const period = this.state.data && this.state.data.period;
        return period ? this.range(period.from, period.to) : "";
    }

    get comparedLabel() {
        const period = this.state.data && this.state.data.period;
        if (!period) {
            return "";
        }
        return _t("Compared with %(range)s", {
            range: this.range(period.compared_from, period.compared_to),
        });
    }

    get updatedLabel() {
        if (!this.state.fetchedAt) {
            return "";
        }
        return _t("Updated at %(time)s", {
            time: this.state.fetchedAt.reconfigure({ numberingSystem: "latn" }).toFormat("HH:mm"),
        });
    }

    get companiesNotice() {
        const companies = this.state.data && this.state.data.companies;
        if (!companies || companies.active >= companies.allowed) {
            return "";
        }
        return _t(
            "These figures cover %(active)s of your %(allowed)s companies. Tick the others in the company switcher to include them.",
            companies
        );
    }

    get hasFigures() {
        const data = this.state.data;
        return Boolean(data && (data.cards.length || data.blocks.length));
    }

    blockClass(block) {
        return `ga_span_${block.width || 6}`;
    }

    // ------------------------------------------------------------------ interaction

    setPeriod(period) {
        this.state.filters.period = period;
        if (period === "custom") {
            const today = DateTime.now().toISODate();
            this.state.filters.date_from = this.state.filters.date_from || today;
            this.state.filters.date_to = this.state.filters.date_to || today;
        }
        this.load();
    }

    setDate(which, value) {
        if (!value) {
            return;
        }
        this.state.filters[which] = value;
        this.load();
    }

    toggleBranch(branchId) {
        const chosen = this.state.filters.branch_ids;
        const at = chosen.indexOf(branchId);
        if (at === -1) {
            chosen.push(branchId);
        } else {
            chosen.splice(at, 1);
        }
        this.load();
    }

    clearBranches() {
        if (this.state.filters.branch_ids.length) {
            this.state.filters.branch_ids = [];
            this.load();
        }
    }

    openRecords(model, domain, title, context = {}) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: title,
            res_model: model,
            domain,
            views: [
                [false, "list"],
                [false, "form"],
            ],
            // A list opened from a figure is for checking it; a New button there would create a
            // record outside the filter that the figure was counted with.
            context: { ...context, create: false },
            target: "current",
        });
    }
}

registry.category("actions").add("retail_attendance_analytics", AttendanceAnalytics);
