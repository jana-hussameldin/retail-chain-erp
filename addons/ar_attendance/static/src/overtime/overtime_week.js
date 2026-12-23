import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

/**
 * The week around an overtime day: Saturday to Friday, a row a day, so
 * whoever decides can see the rest really was worked. The rows are the server's
 * (hr.attendance._retail_overtime_week); a row's link opens that day's scans.
 */
export class RetailOvertimeWeek extends Component {
    static template = "ar_attendance.OvertimeWeek";
    static props = { ...standardFieldProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
    }

    get week() {
        return this.props.record.data[this.props.name];
    }

    async scans(row) {
        const action = await this.orm.call("hr.attendance", "action_overtime_week_scans",
            [[this.props.record.resId], row.date]);
        await this.action.doAction(action);
    }
}

registry.category("fields").add("rc_overtime_week", {
    component: RetailOvertimeWeek,
    supportedTypes: ["json"],
});
