import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

/**
 * The way into a month close: the two
 * financial months as cards, each saying where its close stands, and the branches as buttons.
 * Sits on month_choice and writes department_id beside it; the server draws the content
 * (retail.attendance.month.close.open.retail_month_pick).
 */
export class RetailMonthPick extends Component {
    static template = "ar_attendance.MonthPick";
    static props = { ...standardFieldProps };

    setup() {
        this.orm = useService("orm");
        this.state = useState({ data: null });
        onWillStart(async () => {
            this.state.data = await this.orm.call(
                "retail.attendance.month.close.open", "retail_month_pick", []);
        });
    }

    get month() {
        return this.props.record.data.month_choice || "previous";
    }

    get branchId() {
        const department = this.props.record.data.department_id;
        return department ? department.id : 0;
    }

    get branch() {
        const branches = this.state.data.branches;
        return branches.find((b) => b.id === this.branchId) || branches[0];
    }

    get chosen() {
        const months = this.state.data.months;
        return months.find((m) => m.key === this.month) || months[0];
    }

    get note() {
        return _t("The close of «%(branch)s» for %(month)s opens, with what is still waiting before it can close.", {
            branch: this.branch.name,
            month: this.chosen.name,
        });
    }

    statusOf(month) {
        return month.status[String(this.branchId)] || month.status["0"];
    }

    pickMonth(key) {
        this.props.record.update({ month_choice: key });
    }

    pickBranch(branch) {
        this.props.record.update({
            department_id: branch.id ? { id: branch.id, display_name: branch.name } : false,
        });
    }
}

registry.category("fields").add("rc_month_pick", {
    component: RetailMonthPick,
    supportedTypes: ["selection"],
    fieldDependencies: [{ name: "department_id", type: "many2one", relation: "hr.department" }],
});
