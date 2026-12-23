import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import { Component, onWillStart, onWillUpdateProps, useState } from "@odoo/owl";

const MODEL = "retail.attendance.month.close";
// How many absences the panel lists before "and N more".
const SHOWN = 6;
const RING = 2 * Math.PI * 40;

/**
 * The month close's absence panel: how many absences still wait before the
 * month may close, how far the month has come, the branches they wait in, and each one a press
 * away. The close button itself stays shut on the server (action_close) until the count is zero.
 */
export class AbsenceGate extends Component {
    static template = "ar_leave.AbsenceGate";
    static props = standardWidgetProps;

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ gate: null, branch: 0 });
        onWillStart(() => this.load(this.props.record.resId));
        onWillUpdateProps((next) => {
            if (next.record.resId !== this.props.record.resId) {
                this.state.branch = 0;
                return this.load(next.record.resId);
            }
        });
    }

    async load(resId) {
        this.state.gate = resId ? await this.orm.call(MODEL, "retail_absence_gate", [[resId]]) : null;
    }

    get rows() {
        const rows = this.state.gate.rows;
        return this.state.branch ? rows.filter((r) => r.branch_id === this.state.branch) : rows;
    }

    get shown() {
        return this.rows.slice(0, SHOWN);
    }

    get more() {
        return Math.max(this.rows.length - SHOWN, 0);
    }

    get progress() {
        const { decided, total } = this.state.gate;
        return _t("%(done)s of %(total)s classified · the month closes once the rest are done", {
            done: decided,
            total,
        });
    }

    get moreLabel() {
        return _t("And %(count)s more", { count: this.more });
    }

    get ringOffset() {
        const { decided, total } = this.state.gate;
        return RING * (1 - (total ? decided / total : 0));
    }

    get ring() {
        return RING;
    }

    initials(name) {
        return (name || "").split(/\s+/).slice(0, 2).map((w) => w[0] || "").join("");
    }

    pick(branchId) {
        this.state.branch = this.state.branch === branchId ? 0 : branchId;
    }

    async openAll() {
        const action = await this.orm.call(MODEL, "action_view_undecided_absences", [[this.props.record.resId]]);
        return this.action.doAction(action);
    }

    openOne(id) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "retail.absence.review",
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }
}

registry.category("view_widgets").add("rc_absence_gate", { component: AbsenceGate });
