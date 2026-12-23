import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

/**
 * The people no terminal knows yet, one card each: where they work, since
 * when, their branch's terminals and the numbers on them that belong to nobody -- and the link
 * made from here. A linked person leaves the page; the board's card drops with them.
 */
export class RetailUnlinkedFingerprints extends Component {
    static template = "retail_dashboard.UnlinkedFingerprints";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            loading: true,
            employees: [],
            unknownCount: 0,
            canLink: false,
            branch: null,
            term: "",
            // Per employee id: the number picked from the list, or typed with its terminal.
            pick: {},
            busy: null,
        });
        onWillStart(() => this.load());
    }

    get filters() {
        return (this.props.action.params && this.props.action.params.filters) || {};
    }

    async load() {
        this.state.loading = true;
        try {
            const data = await this.orm.call("retail.dashboard", "fetch_unlinked_fingerprints", [
                this.filters,
            ]);
            this.state.employees = data.employees;
            this.state.unknownCount = data.unknown_count;
            this.state.canLink = data.can_link;
            for (const employee of data.employees) {
                const probable = employee.numbers.find((number) => number.probable);
                this.state.pick[employee.id] = {
                    numberId: probable ? probable.id : null,
                    code: "",
                    deviceId: employee.devices.length ? employee.devices[0].id : null,
                };
            }
        } finally {
            this.state.loading = false;
        }
    }

    get branches() {
        const seen = new Map();
        for (const employee of this.state.employees) {
            const entry = seen.get(employee.branch_id) || { id: employee.branch_id, name: employee.branch, count: 0 };
            entry.count++;
            seen.set(employee.branch_id, entry);
        }
        return [...seen.values()];
    }

    get shown() {
        const term = this.state.term.trim().toLowerCase();
        return this.state.employees.filter(
            (employee) =>
                (this.state.branch === null || employee.branch_id === this.state.branch) &&
                (!term || employee.name.toLowerCase().includes(term))
        );
    }

    initials(name) {
        return name
            .split(/\s+/)
            .filter(Boolean)
            .slice(0, 2)
            .map((word) => word[0])
            .join("");
    }

    pickNumber(employee, number) {
        Object.assign(this.state.pick[employee.id], { numberId: number.id, code: "" });
    }

    typeCode(employee, ev) {
        Object.assign(this.state.pick[employee.id], { code: ev.target.value, numberId: null });
    }

    pickDevice(employee, ev) {
        this.state.pick[employee.id].deviceId = parseInt(ev.target.value) || null;
    }

    /** {code, deviceId} the link button would record, or null while nothing is chosen. */
    choice(employee) {
        const pick = this.state.pick[employee.id];
        if (pick.numberId) {
            const number = employee.numbers.find((row) => row.id === pick.numberId);
            return number ? { code: number.code, deviceId: number.device_id } : null;
        }
        const code = (pick.code || "").trim();
        return code && pick.deviceId ? { code, deviceId: pick.deviceId } : null;
    }

    linkLabel(employee) {
        const choice = this.choice(employee);
        if (choice) {
            return _t("Link number %(code)s", { code: choice.code });
        }
        return employee.numbers.length ? _t("Choose a number first") : _t("Link");
    }

    async link(employee) {
        const choice = this.choice(employee);
        if (!choice || this.state.busy) {
            return;
        }
        this.state.busy = employee.id;
        try {
            const result = await this.orm.call("retail.dashboard", "link_fingerprint", [
                employee.id,
                choice.deviceId,
                choice.code,
            ]);
            this.notification.add(result.message, { type: "success" });
            this.drop(employee, choice);
        } finally {
            this.state.busy = null;
        }
    }

    async notExpected(employee) {
        if (this.state.busy) {
            return;
        }
        this.state.busy = employee.id;
        try {
            await this.orm.call("retail.dashboard", "mark_no_fingerprint_expected", [employee.id]);
            this.notification.add(_t("%(name)s is marked as not expected to scan.", { name: employee.name }), {
                type: "info",
            });
            this.drop(employee, null);
        } finally {
            this.state.busy = null;
        }
    }

    /** The person leaves the page, and a number just given to them leaves everybody's list. */
    drop(employee, choice) {
        this.state.employees = this.state.employees.filter((row) => row.id !== employee.id);
        if (!choice) {
            return;
        }
        let taken = false;
        for (const row of this.state.employees) {
            const before = row.numbers.length;
            row.numbers = row.numbers.filter(
                (number) => !(number.device_id === choice.deviceId && number.code === choice.code)
            );
            taken = taken || row.numbers.length !== before;
            const pick = this.state.pick[row.id];
            if (pick.numberId && !row.numbers.some((number) => number.id === pick.numberId)) {
                pick.numberId = null;
            }
        }
        const listed = employee.numbers.some(
            (number) => number.device_id === choice.deviceId && number.code === choice.code
        );
        if (taken || listed) {
            this.state.unknownCount = Math.max(0, this.state.unknownCount - 1);
        }
    }

    openEmployee(employee) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "hr.employee",
            res_id: employee.id,
            views: [[false, "form"]],
            target: "current",
        });
    }
}

registry.category("actions").add("retail_unlinked_fingerprints", RetailUnlinkedFingerprints);
