import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

/**
 * The week as a grid (wizards/retail_roster_board.py): people down the side, days across,
 * each cell its shift. It only shows; "Assign Shifts" is where the week is changed, with its
 * lock and deadline, and the grid reloads when it closes.
 */
export class RetailRosterBoard extends Component {
    static template = "ar_attendance.RosterBoard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ board: null, loading: true });
        const params = (this.props.action && this.props.action.params) || {};
        onWillStart(() => this.load(params.department_id || false, params.week_start || false));
    }

    async load(departmentId = false, weekStart = false) {
        this.state.loading = true;
        this.state.board = await this.orm.call(
            "retail.roster.board", "retail_roster_board", [departmentId, weekStart]
        );
        this.state.loading = false;
    }

    shiftWeek(days) {
        const start = new Date(this.state.board.week_start + "T00:00:00Z");
        start.setUTCDate(start.getUTCDate() + days);
        this.load(this.state.board.department_id, start.toISOString().slice(0, 10));
    }

    selectBranch(ev) {
        this.load(parseInt(ev.target.value), this.state.board.week_start);
    }

    initial(name) {
        return (name || "?").trim().charAt(0);
    }

    async assign() {
        const board = this.state.board;
        await this.action.doAction({
            type: "ir.actions.client",
            tag: "retail_shift_entry",
            params: { department_id: board.department_id, week_start: board.week_start },
        });
    }

    openList() {
        this.action.doAction("ar_attendance.action_shift_roster");
    }
}

registry.category("actions").add("retail_roster_board", RetailRosterBoard);
