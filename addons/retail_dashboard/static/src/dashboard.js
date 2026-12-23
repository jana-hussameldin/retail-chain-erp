import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { deserializeDateTime } from "@web/core/l10n/dates";
import { KpiCard } from "./components/kpi_card";
import { TasksBar } from "./components/tasks_bar";
import { Zaki, useZaki } from "./components/zaki";
import { RetailMonthCard } from "@ar_theme/month_card/month_card";
import { financialMonth } from "@ar_theme/quick_list/quick_list";

// What the "today" ring itself shows; the "Today" section leaves these to it.
const TODAY_HERO_KEYS = ["present_today", "late_today", "not_in_today", "absent_today", "pending_today"];

// The tabs, in the order they appear down the rail. Attendance and payroll tabs are not here until
// somebody decides what belongs on them. A tab that opens onto the same screen as Overview reads as
// broken, and the figures they would carry already sit on the cards, one click from their rows.
// Leave was activated with no balance yet (phase 2): these cards count requests and their state,
// never a day against an allowance that does not exist.
const TABS = [
    { id: "overview", label: _t("Overview"), icon: "fa-th-large" },
    { id: "branches", label: _t("Branches"), icon: "fa-building-o" },
    // How many the company loses and why, to bring it down step by step.
    { id: "turnover", label: _t("Turnover"), icon: "fa-sign-out" },
    { id: "leaves", label: _t("Leave"), icon: "fa-plane" },
    { id: "recruitment", label: _t("Recruitment"), icon: "fa-user-plus" },
];

const PERIODS = [
    { id: "today", label: _t("Today") },
    { id: "week", label: _t("This week") },
    { id: "month", label: _t("This month") },
    { id: "previous_month", label: _t("Previous month") },
    { id: "custom", label: _t("Custom") },
];

export class RetailDashboard extends Component {
    static template = "retail_dashboard.Dashboard";
    static components = { KpiCard, TasksBar, RetailMonthCard, Zaki };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.badge = useService("retail_task_badge");
        this.action = useService("action");
        this.notification = useService("notification");
        this.tabs = TABS;
        this.periods = PERIODS;

        this.state = useState({
            tab: "overview",
            railOpen: true,
            loading: true,
            failed: false,
            notifying: false,
            data: null,
            tasks: [],
            fetchedAt: null,
            branches: [],
            departments: [],
            filters: this.emptyFilters(),
            // A month stepped to past the previous one: a custom period holding that month.
            monthOffset: null,
        });

        this.zaki = useZaki({ name: () => (this.state.data && this.state.data.reader_name) || "" });

        onWillStart(async () => {
            const [preferences, branches] = await Promise.all([
                this.orm.call("res.users.settings", "retail_dashboard_preferences", []),
                this.orm.call("retail.dashboard", "fetch_branches", []),
            ]);
            this.state.branches = branches;
            if (preferences.filters) {
                Object.assign(this.state.filters, preferences.filters);
                // A saved branch that has since been closed, or moved out of this person's
                // reach, would filter to nothing with no chip on screen to explain why.
                const known = new Set(branches.map((branch) => branch.id));
                this.state.filters.branch_ids = (this.state.filters.branch_ids || []).filter((id) =>
                    known.has(id)
                );
            }
            await this.load();
        });
    }

    emptyFilters() {
        return {
            branch_ids: [],
            department_ids: [],
            period: "month",
            date_from: null,
            date_to: null,
            employee_status: "active",
        };
    }

    // ------------------------------------------------------------------ data

    async load(force = false) {
        // A slower answer to older filters must not overwrite the newer one, nor end its loading.
        const seq = (this.loadSeq = (this.loadSeq || 0) + 1);
        this.state.loading = true;
        try {
            // What waits on the viewer is theirs whatever the filters say, so it is read beside
            // the figures rather than through them.
            const [data, tasks] = await Promise.all([
                this.orm.call("retail.dashboard", "fetch_overview", [
                    Object.assign({}, this.state.filters),
                ], { force }),
                this.orm.call("retail.task.board", "fetch_tasks", [], { force }),
            ]);
            if (seq !== this.loadSeq) {
                return;
            }
            this.state.data = data;
            this.state.tasks = tasks;
            this.badge.show(tasks);
            this.state.fetchedAt = new Date(Date.now() - (data.age_seconds || 0) * 1000);
            this.state.failed = false;
        } catch (error) {
            // Said on the page with a way to try again, and the figures already there stay up
            // marked as older, rather than Odoo's error dialog over a blank screen.
            if (seq === this.loadSeq) {
                this.state.failed = true;
            }
            console.warn("Retail dashboard: figures did not load", error);
        } finally {
            // Whatever happened, the skeletons come down. A dashboard stuck mid-load with no
            // explanation is the state people close the tab on.
            if (seq === this.loadSeq) {
                this.state.loading = false;
            }
        }
    }

    /**
     * How long ago the figures were read, in words.
     *
     * There is no timer refreshing this screen. Numbers that move while somebody is reading them
     * cost more attention than they save, and the honest version is a quiet line saying how old
     * they are beside a button that reads them again.
     */
    get lastUpdated() {
        if (!this.state.fetchedAt) {
            return "";
        }
        const minutes = Math.floor((Date.now() - this.state.fetchedAt.getTime()) / 60000);
        if (minutes < 1) {
            return _t("just now");
        }
        return _t("%s min ago", minutes);
    }

    // Whole sentences with placeholders rather than words wrapped around a t-esc. A fragment like
    // "has the most late arrivals" reaches the translator on its own, cannot be put in Arabic
    // word order, and breaks apart in a right-to-left layout.
    get insightLine() {
        const insight = this.state.data && this.state.data.insight;
        if (!insight) {
            return "";
        }
        return _t("%(branch)s has the most late arrivals this period: %(count)s.", {
            branch: insight.name,
            count: insight.count,
        });
    }

    // ------------------------------------------------------------------ sections

    cardsOf(group) {
        const cards = (this.state.data && this.state.data.cards) || [];
        return cards.filter((card) => (card.group || "month") === group);
    }

    /** A section's cards as the page lays them out. Under the "today" ring the "Today" section
     * keeps only what the ring does not already say: present, late, not in, absent and waiting
     * were printed twice, once on the ring and again as cards right below it (UX review,
     * ). */
    shownCardsOf(group) {
        const cards = this.cardsOf(group);
        if (group !== "today" || !this.todayHero) {
            return cards;
        }
        return cards.filter((card) => !TODAY_HERO_KEYS.includes(card.key));
    }

    get sections() {
        return [
            // Without the "today" panel (a viewer who may not read today's attendance) the head
            // count has nowhere else to show, so it gets a section of its own.
            ...(this.todayHero ? [] : [{ id: "people", title: _t("People"), icon: "fa-users" }]),
            { id: "today", title: _t("Today"), icon: "fa-sun-o" },
            // The owner's and the CCO's: the best branch this month.
            { id: "commitment", title: _t("Commitment"), icon: "fa-trophy" },
            { id: "month", title: this.periodTitle, icon: "fa-calendar" },
            { id: "follow_up", title: _t("Needs follow-up"), icon: "fa-bell-o" },
        ].filter((section) => this.shownCardsOf(section.id).length);
    }

    get periodTitle() {
        const labels = {
            today: _t("Today's figures"),
            week: _t("This week"),
            month: _t("This financial month"),
            previous_month: _t("Previous financial month"),
            custom: _t("The chosen period"),
        };
        return labels[this.state.filters.period] || labels.month;
    }

    get periodRange() {
        const period = this.state.data && this.state.data.period;
        if (!period) {
            return "";
        }
        // Latin digits and the month by name, as the analytics pages say a period: the locale's own
        // date gave "٢٠٢٦/٠٩/٢١" here while every figure around it was "2026".
        const day = (iso) => luxon.DateTime.fromISO(iso).reconfigure({ numberingSystem: "latn" }).toFormat("d MMM yyyy");
        return _t("%(from)s to %(to)s", { from: day(period.from), to: day(period.to) });
    }

    // The ring on the "today" panel: who came, out of everyone who was expected so far.
    get todayHero() {
        const byKey = Object.fromEntries(this.cardsOf("today").map((card) => [card.key, card]));
        if (!byKey.present_today) {
            return null;
        }
        const present = byKey.present_today.value || 0;
        const absent = (byKey.absent_today && byKey.absent_today.value) || 0;
        const late = (byKey.late_today && byKey.late_today.value) || 0;
        const notIn = (byKey.not_in_today && byKey.not_in_today.value) || 0;
        const pending = (byKey.pending_today && byKey.pending_today.value) || 0;
        const employees = this.cardsOf("people")[0];
        // The server's rate, the same definition as on each branch card: present out of present,
        // absent and late-not-arrived-yet. Counting it here from two cards left out the last.
        const today = this.state.data.today_rate;
        const expected = today ? today.expected.value : present + absent;
        // null when nobody is expected yet: a neutral ring, as on the branch cards, not "0%".
        const rate = today ? today.rate.value ?? null : expected ? Math.round((present / expected) * 100) : null;
        return {
            cards: byKey,
            today,
            present,
            absent,
            late,
            notIn,
            pending,
            expected,
            rate,
            employees: employees ? employees.value : null,
            ring: `conic-gradient(var(--rc-good) ${(rate || 0) * 3.6}deg, var(--rc-ring-rest) 0deg)`,
        };
    }

    /** Today's rows behind a figure of the ring or of a branch card, grouped by status so the
     * list shows how the number is made up. */
    openToday(domain, label) {
        if (!domain) {
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: label,
            res_model: "retail.attendance.today",
            domain,
            views: [
                [false, "list"],
                [false, "form"],
            ],
            context: { group_by: ["status"] },
            target: "current",
        });
    }

    openRate() {
        const today = this.state.data && this.state.data.today_rate;
        this.openToday(today && today.rate.domain, _t("Attendance today"));
    }

    get allBranchesOn() {
        return !this.state.filters.branch_ids.length;
    }

    selectAllBranches() {
        this.state.filters.branch_ids.splice(0);
        this.load();
    }

    rateClass(rate) {
        if (rate === null || rate === undefined) {
            return "rc_rate_none";
        }
        return rate >= 90 ? "rc_rate_good" : rate >= 75 ? "rc_rate_warn" : "rc_rate_bad";
    }

    terminalLine(branch) {
        if (!branch.devices) {
            return _t("No terminal registered");
        }
        return branch.devices === 1
            ? _t("One terminal")
            : _t("%(count)s terminals", { count: branch.devices });
    }

    // What the light means, in words. Colour alone is not enough: red covers both a terminal that
    // has stopped and a branch that has none, and somebody reading it in a meeting needs to know
    // which. The branch with no terminal is already named by terminalLine. "Last connection 40
    // minutes ago" is written by the server (link_text), because it has to be worded in the
    // reader's language and a number spliced into a template gets Arabic plurals wrong. Only the
    // terminal that has never reported has no time to give.
    linkLine(branch) {
        if (branch.link_text) {
            return branch.link_text;
        }
        return branch.status === "silent" ? _t("This terminal has never reported") : "";
    }

    // The exact time on hover: a light says "over a day", not whether that is 25 hours or 25 days.
    lastSeenTitle(branch) {
        return branch.last_seen
            ? deserializeDateTime(branch.last_seen).reconfigure({ numberingSystem: "latn" }).toFormat("d MMM yyyy HH:mm")
            : "";
    }

    // ------------------------------------------------------------------ interaction

    selectTab(tab) {
        if (tab.blocked) {
            this.notification.add(
                _t("The leave module has not been built yet, so there is nothing here to show."),
                { type: "info" }
            );
            return;
        }
        this.state.tab = tab.id;
    }

    // ------------------------------------------------------------------ Zaki

    zakiRest(card, trend) {
        this.zaki.rest(card.key, () => this.zakiReading(card, trend));
    }

    zakiLeave(card) {
        this.zaki.leave(card.key);
    }

    /**
     * What Zaki says of a card: how it is counted, how it stands against the previous period, and
     * on a card that waits on somebody, what is to be done. His face goes with the figure, read
     * against what the card means: fewer days deducted is good news, more is not.
     */
    zakiReading(card, trend) {
        const lines = [card.how || card.hint || card.sub || _t("A click opens the rows behind this figure.")];
        const moving = trend && !trend.flat;
        if (moving) {
            lines.push(trend.good
                ? _t("%(delta)s against the previous period: better.", { delta: trend.label })
                : _t("%(delta)s against the previous period: worth a look.", { delta: trend.label }));
        }
        if (card.todo && card.value) {
            lines.push(card.todo);
        }
        let mood = null;
        if (moving) {
            mood = trend.good ? "happy" : "worried";
        } else if (["warning", "alert"].includes(card.tone)) {
            mood = card.value ? "worried" : "happy";
        } else if (card.tone === "positive" && card.value) {
            mood = "happy";
        }
        let offer = null;
        if (card.value && (card.model || card.action)) {
            const waiting = card.group === "follow_up";
            offer = {
                question: waiting ? _t("Shall we open them now?") : _t("Shall I show you what it counts?"),
                label: waiting ? _t("Open them") : _t("Yes, show me"),
                open: () => this.openCard(card),
            };
        }
        return { title: _t("Zaki · %(card)s", { card: card.label }), text: lines.join("\n"), mood, offer };
    }

    /** A click on the ring: Zaki takes the rate apart, each part opening today's rows. */
    zakiRing() {
        const today = this.state.data && this.state.data.today_rate;
        if (!today) {
            this.openRate();
            return;
        }
        const part = (sign, label, figure, total = false) => ({
            sign, label, total, value: today[figure].value,
            open: () => this.openToday(today[figure].domain, label),
        });
        const steps = [
            part("", _t("Present"), "present"),
            part("+", _t("Late, not in yet"), "not_arrived"),
            part("+", _t("Absent"), "absent"),
            part("=", _t("Expected so far"), "expected", true),
        ];
        const footer = today.rate.value === null ? _t("Nobody is expected yet.")
            : _t("%(present)s ÷ %(expected)s = %(rate)s%", {
                present: today.present.value, expected: today.expected.value, rate: today.rate.value });
        this.zaki.explain(_t("How attendance today is counted"), steps, footer);
    }

    // ------------------------------------------------------------------ turnover

    get turnover() {
        return (this.state.data && this.state.data.turnover) || null;
    }

    /** A bar's length as a share of the longest bar beside it, so the eye compares like with like. */
    barPercent(value, rows, key) {
        const max = Math.max(...rows.map((row) => row[key] || 0), 0);
        return max ? Math.max(Math.round(((value || 0) / max) * 100), value ? 4 : 0) : 0;
    }

    /** One month's leavers out of its average head count: 2% is ordinary, past 5% is a loss. */
    monthRateClass(rate) {
        return rate > 5 ? "rc_rate_bad" : rate > 2 ? "rc_rate_warn" : "rc_rate_good";
    }

    /** A year's turnover for a branch: a quarter of its people is already a lot for a shop. */
    yearRateClass(rate) {
        return rate > 50 ? "rc_rate_bad" : rate > 25 ? "rc_rate_warn" : "rc_rate_good";
    }

    // ------------------------------------------------------------------ late rosters

    get lateRosters() {
        return (this.state.data && this.state.data.late_rosters) || [];
    }

    /** Ask HR for the branch's roster. The server checks who may press it and the one-hour gap; it answers with
     * the panel as it now stands, so "last notice" moves at once without reading the board again. */
    async notifyRoster(row) {
        this.state.notifying = row.id;
        try {
            const rows = await this.orm.call("retail.dashboard",
                "action_retail_notify_roster", [row.id]);
            this.state.data.late_rosters = rows;
            this.notification.add(_t("HR was asked for the roster of %(branch)s.", { branch: row.name }),
                { type: "success" });
        } finally {
            this.state.notifying = false;
        }
    }

    openNotices(row) {
        this.openCard({
            label: row.last.label,
            model: "retail.roster.notice",
            domain: row.last.domain,
            list_view: "retail_dashboard.view_roster_notice_list",
        });
    }

    openLeavers(label, domain) {
        this.openCard({ label, model: "hr.employee", domain });
    }

    openMonthMap() {
        this.action.doAction("ar_attendance.action_month_map");
    }

    openCard(card) {
        // A card that stands for a whole screen opens that screen: the commitment card is the
        // ranking's headline, and its rows alone would not say who came first.
        if (card.action) {
            this.action.doAction(card.action);
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: card.label,
            res_model: card.model,
            domain: card.domain,
            views: [
                [false, "list"],
                [false, "form"],
            ],
            context: card.list_view ? { list_view_ref: card.list_view } : {},
            target: "current",
        });
    }

    toggleRail() {
        this.state.railOpen = !this.state.railOpen;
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

    // ------------------------------------------------------------ the month card The month on this
    // board in the card every screen uses, when the period is a financial month: this one, the
    // previous one, or any other stepped to.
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
        const latin = (date) => date.reconfigure({ numberingSystem: "latn" });
        if (offset === null) {
            if (this.state.filters.period !== "custom") {
                return null;
            }
            // The reader's own range, in the same card.
            const { date_from: from, date_to: to } = this.state.filters;
            return {
                name: _t("Custom period"),
                period: from && to
                    ? `${latin(luxon.DateTime.fromISO(from)).toFormat("d MMMM yyyy")} ← ${latin(luxon.DateTime.fromISO(to)).toFormat("d MMMM yyyy")}`
                    : _t("Choose the first and the last day"),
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
    setCustomRange(from, to) {
        this.state.monthOffset = null;
        this.state.filters.period = "custom";
        this.state.filters.date_from = from;
        this.state.filters.date_to = to;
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
        this.state.filters.period = "custom";
        this.state.filters.date_from = start.toISODate();
        this.state.filters.date_to = end.toISODate();
        this.state.monthOffset = offset;
        this.load();
    }

    setPeriod(period) {
        this.state.monthOffset = null;
        this.state.filters.period = period;
        if (period !== "custom") {
            this.state.filters.date_from = null;
            this.state.filters.date_to = null;
        }
        this.load();
    }

    setCustomDate(which, value) {
        this.state.monthOffset = null;
        this.state.filters[which] = value || null;
        if (this.state.filters.date_from && this.state.filters.date_to) {
            this.load();
        }
    }

    setEmployeeStatus(status) {
        this.state.filters.employee_status = status;
        this.load();
    }

    resetFilters() {
        this.state.filters = this.emptyFilters();
        this.load();
    }

    async saveFilters() {
        await this.orm.call("res.users.settings", "retail_dashboard_save", [], {
            filters: Object.assign({}, this.state.filters),
        });
        this.notification.add(_t("Saved. This dashboard will open on these filters."), {
            type: "success",
        });
    }

    get filtersAreDefault() {
        const now = this.state.filters;
        const empty = this.emptyFilters();
        return (
            now.branch_ids.length === 0 &&
            now.department_ids.length === 0 &&
            now.period === empty.period &&
            now.employee_status === empty.employee_status
        );
    }
}

registry.category("actions").add("retail_dashboard", RetailDashboard);
