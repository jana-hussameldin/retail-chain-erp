import { useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { ActivityScreen } from "../screen";
import { exactWhen, hours, initials, sinceWhen, timeOnly } from "../utils";

const FILTERS = [
    ["all", "الكل"],
    ["online", "أونلاين"],
    ["active", "نشطون"],
    ["rare", "قليلو الدخول"],
    ["never", "لم يدخلوا"],
];

/**
 * Every account and how it used the system in the period (models/activity_dashboard.py,
 * get_accounts): the most used first, each with the last time it opened the system. Opened from
 * the overview's figures with the matching filter and the same period. A row opens that account's
 * sessions in the period.
 */
export class RetailActivityAccounts extends ActivityScreen {
    static template = "retail_activity.Accounts";

    setup() {
        super.setup();
        const params = this.props.action?.params || {};
        this.filters = FILTERS;
        this.view = useState({ filter: params.filter || "all", search: "" });
        Object.assign(this, { exactWhen, hours, initials, sinceWhen, timeOnly });
    }

    fetch(filters) {
        return this.orm.call("retail.activity.dashboard", "get_accounts", [filters]);
    }

    get rows() {
        const { filter, search } = this.view;
        const needle = search.trim().toLowerCase();
        return this.state.data.rows.filter((row) => {
            const kept = filter === "all" || row.status === filter;
            return kept && (!needle || `${row.name} ${row.where}`.toLowerCase().includes(needle));
        });
    }

    statusLabel(status) {
        return { online: "نشط", active: "نشط", rare: "قليل الدخول", never: "لم يدخل" }[status];
    }

    setFilter(key) {
        this.view.filter = key;
    }

    onSearch(ev) {
        this.view.search = ev.target.value;
    }
}

registry.category("actions").add("retail_activity_accounts", RetailActivityAccounts);
