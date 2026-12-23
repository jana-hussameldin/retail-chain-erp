import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { RetailMonthCard } from "@ar_theme/month_card/month_card";
import { MonthPersonDialog } from "./month_person";

const { DateTime } = luxon;

/**
 * The month at a glance (models/retail_month_map.py): a row per person, a square per day.
 * A square opens its day and a name the person's whole month (month_person.js); the order is by
 * name, or the least kept first. One branch at a time, picked from the cards above, and the legend
 * shows one kind of day alone, with the people who have any.
 */
export class RetailMonthMap extends Component {
    static template = "ar_attendance.MonthMap";
    static components = { RetailMonthCard };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.dialog = useService("dialog");
        this.state = useState({ map: null, loading: true, worstFirst: false, only: false, failed: false });
        // Not awaited, or the screen stays blank and its skeleton is never seen.
        onWillStart(() => { this.load(); });
    }

    async load(departmentId = false, anchor = false) {
        this.state.loading = true;
        this.state.failed = false;
        this.retry = () => this.load(departmentId, anchor);
        try {
            this.state.map = await this.orm.call(
                "retail.attendance.month.map", "retail_month_map", [departmentId, anchor]
            );
        } catch (error) {
            this.state.failed = true;
            throw error;
        } finally {
            this.state.loading = false;
        }
    }

    get rows() {
        const only = this.state.only;
        const rows = this.state.map.rows.filter(
            (row) => !only || row.cells.some((cell) => cell.tone === only));
        if (this.state.worstFirst) {
            rows.sort((a, b) => (a.kept ?? 101) - (b.kept ?? 101));
        }
        return rows;
    }

    shiftMonth(direction) {
        const map = this.state.map;
        const edge = new Date((direction < 0 ? map.date_from : map.date_to) + "T00:00:00Z");
        edge.setUTCDate(edge.getUTCDate() + direction);
        this.load(map.department_id, edge.toISOString().slice(0, 10));
    }

    /** The month by name -- the one it ends in, as payroll names it -- and its span. */
    get monthName() {
        return DateTime.fromISO(this.state.map.date_to).toFormat("MMMM yyyy");
    }
    get monthPeriod() {
        const from = DateTime.fromISO(this.state.map.date_from);
        const to = DateTime.fromISO(this.state.map.date_to);
        return `${from.toFormat("d MMMM")} ← ${to.toFormat("d MMMM yyyy")}`;
    }
    get isCurrentMonth() {
        const today = DateTime.local().toISODate();
        return this.state.map.date_from <= today && today <= this.state.map.date_to;
    }
    currentMonth() {
        this.load(this.state.map.department_id, false);
    }

    selectBranch(branchId) {
        this.load(branchId, this.state.map.date_from);
    }

    toggleOnly(tone) {
        this.state.only = this.state.only === tone ? false : tone;
    }

    cellClass(cell, index) {
        const dim = this.state.only && this.state.only !== cell.tone ? "o_rc_dim" : "";
        const day = this.state.map.days[index];
        const start = index && day && day.month_start ? "o_rc_mm_start" : "";
        return `o_rc_mm_cell o_rc_t_${cell.tone} ${dim} ${start}`;
    }

    keptTone(kept) {
        if (kept === null) {
            return "";
        }
        return kept >= 90 ? "o_rc_good" : kept >= 75 ? "o_rc_mid" : "o_rc_bad";
    }

    /** A name opens the month; a square opens it on its day. */
    openPerson(row, date = false) {
        this.dialog.add(MonthPersonDialog, {
            employeeId: row.id, name: row.name, anchor: this.state.map.date_from, date,
        });
    }
}

registry.category("actions").add("retail_month_map", RetailMonthMap);
