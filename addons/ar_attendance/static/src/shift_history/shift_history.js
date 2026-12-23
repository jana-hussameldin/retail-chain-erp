import { Component, onWillStart, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const { DateTime } = luxon;

/**
 * One person's shifts over a calendar year («كل موظف هيستوري وردياته السنوي يكون
 * موجود بشكل كامل»): twelve months of days, each coloured by the shift the roster gave it, the day
 * off, or the absence or leave over it; the totals beside, and the weeks the shift or the day off
 * changed, and every change made to a day already entered -- before, after, who and why -- so
 * correcting a day never loses what it said (retail.shift.roster.log). The figures are
 * retail.shift.entry.retail_shift_history.
 *
 * Opened from a name on the shift entry screen (ShiftHistoryDialog) and from the employee's file
 * (the retail_shift_history action).
 */
export class ShiftHistory extends Component {
    static template = "ar_attendance.ShiftHistory";
    static props = { employeeId: Number };

    setup() {
        this.orm = useService("orm");
        this.state = useState({ data: null, picked: null });
        onWillStart(() => this.load(false));
    }

    async load(year) {
        this.state.data = await this.orm.call(
            "retail.shift.entry", "retail_shift_history", [this.props.employeeId, year]);
        this.state.picked = null;
    }

    /** Twelve months, each its days in weeks that begin on Saturday, as the roster's do. */
    get months() {
        const { year, days } = this.state.data;
        const months = [];
        for (let month = 1; month <= 12; month++) {
            const first = DateTime.fromObject({ year, month, day: 1 });
            // luxon counts Monday 1 to Sunday 7; Saturday (6) opens the week.
            const cells = Array.from({ length: (first.weekday + 1) % 7 }, (_, i) => ({ key: `b${i}` }));
            for (let day = 1; day <= first.daysInMonth; day++) {
                const key = first.set({ day }).toISODate();
                const [code, label, copied, edited] = days[key] || ["", "", false, false];
                cells.push({ key, day, code, label, copied, edited });
            }
            months.push({ key: month, name: first.toFormat("MMMM"), cells });
        }
        return months;
    }

    cellClass(cell) {
        if (!cell.day) {
            return "o_rc_sh_d o_rc_sh_blank";
        }
        const empty = cell.key > this.state.data.today ? "future" : "none";
        return `o_rc_sh_d o_rc_sh_${cell.code || empty}${cell.copied ? " o_rc_sh_copied" : ""}`
            + (cell.edited ? " o_rc_sh_edited" : "")
            + (this.state.picked && this.state.picked.key === cell.key ? " o_rc_sh_on" : "");
    }

    pick(cell) {
        if (cell.day) {
            this.state.picked = cell;
        }
    }

    pickedDate() {
        return DateTime.fromISO(this.state.picked.key).toFormat("cccc d/M");
    }

    changeWhen(change) {
        const date = DateTime.fromISO(change.date).toFormat("d/M");
        return change.what === "rest"
            ? _t("From %(date)s, the day off:", { date })
            : _t("From %(date)s:", { date });
    }

    editDate(edit) {
        return DateTime.fromISO(edit.date).toFormat("cccc d/M");
    }

    editWho(edit) {
        return edit.reason
            ? _t("%(by)s on %(on)s: «%(reason)s»", edit)
            : _t("%(by)s on %(on)s", edit);
    }

    daysText(count) {
        return _t("%(count)s days", { count });
    }
}

export class ShiftHistoryDialog extends Component {
    static template = "ar_attendance.ShiftHistoryDialog";
    static components = { Dialog, ShiftHistory };
    static props = { employeeId: Number, close: Function };
}

export class ShiftHistoryAction extends Component {
    static template = "ar_attendance.ShiftHistoryAction";
    static components = { ShiftHistory };
    static props = ["*"];

    get employeeId() {
        return ((this.props.action && this.props.action.params) || {}).employee_id;
    }
}

registry.category("actions").add("retail_shift_history", ShiftHistoryAction);
