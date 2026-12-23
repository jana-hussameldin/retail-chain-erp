import { Component, onWillStart, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";

/**
 * One person's month over the month map: the day pressed with its scans, its
 * shift, what was counted, the rule and HR's word, and every day of the month one press away, each
 * with the step that made its deduction and the total so far. One read for the whole month
 * (models/retail_month_person.py); HR decides on the day's own form, opened from here.
 */
export class MonthPersonDialog extends Component {
    static template = "ar_attendance.MonthPersonDialog";
    static components = { Dialog };
    static props = {
        employeeId: Number,
        name: String,
        anchor: String,
        date: { type: [String, Boolean], optional: true },
        close: Function,
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ data: null, failed: false, date: this.props.date || false });
        // Not awaited: the dialog opens at once, on its skeleton.
        onWillStart(() => { this.load(); });
    }

    async load() {
        this.state.failed = false;
        try {
            this.state.data = await this.orm.call(
                "retail.attendance.month.map", "retail_month_person",
                [this.props.employeeId, this.props.anchor]);
        } catch (error) {
            this.state.failed = true;
            throw error;
        }
    }

    get index() {
        return this.state.data.days.findIndex((day) => day.date === this.state.date);
    }
    get day() {
        return this.state.data.days[this.index];
    }

    show(date) {
        this.state.date = date;
    }
    step(delta) {
        const day = this.state.data.days[this.index + delta];
        if (day) {
            this.show(day.date);
        }
    }

    daysText(days) {
        return _t("%(days)s day", { days });
    }
    minutesText(minutes) {
        return _t("%(minutes)s min", { minutes });
    }

    openForm() {
        const id = this.day.id;
        this.props.close();
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "retail.attendance.day",
            res_id: id,
            views: [[false, "form"]],
        });
    }
}
