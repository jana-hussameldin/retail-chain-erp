import { Component, markup, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";
import { KanbanController } from "@web/views/kanban/kanban_controller";
import { RecruitmentKanbanView } from "@hr_recruitment/views/recruitment_kanban_view";
import { RetailCopyLink } from "../copy_link/copy_link";

const LOOKS = {
    to_hire: { icon: "fa-users", tone: "purple" },
    new_week: { icon: "fa-inbox", tone: "blue" },
    interviews_today: { icon: "fa-calendar", tone: "orange" },
    hired_month: { icon: "fa-check-circle", tone: "green" },
    hire_days: { icon: "fa-hourglass-half", tone: "red" },
};
const TAB_FILTER = (key) => `retail_listing_${key}`;

/**
 * The four figures above the Job Positions: what is to fill, who applied this
 * week, who is interviewed today, who was hired this month. Each opens its rows. The server sends
 * nothing to anyone but HR, and the bar is then not drawn.
 *
 * Under them the tabs: all the jobs, or only those hiring, on the website or
 * off it. Each tab is a filter of the search view, so the search bar shows it and clears it. Beside
 * the tabs, the jobs website's link to copy for a Facebook post, and the website itself.
 */
export class RetailJobsBoard extends Component {
    static template = "ar_recruitment.JobsBoard";
    static props = {};
    static components = { RetailCopyLink };
    looks = LOOKS;

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ cards: [], tabs: [], active: false, siteUrl: "" });
        onWillStart(async () => {
            [this.state.cards, this.state.tabs, this.state.siteUrl] = await Promise.all([
                this.orm.call("hr.job", "retail_jobs_board", []),
                this.orm.call("hr.job", "retail_jobs_tabs", []),
                this.orm.call("hr.job", "retail_jobs_site_url", []),
            ]);
            this.readActiveTab();
        });
        useBus(this.env.searchModel, "update", () => this.readActiveTab());
    }

    get total() {
        return this.state.tabs.reduce((sum, tab) => sum + tab.count, 0);
    }

    tabItems() {
        const searchModel = this.env.searchModel;
        const items = {};
        for (const item of Object.values(searchModel.searchItems)) {
            const tab = this.state.tabs.find((t) => TAB_FILTER(t.key) === item.name);
            if (tab) {
                items[tab.key] = item;
            }
        }
        return items;
    }

    readActiveTab() {
        const active = new Set(this.env.searchModel.query.map((q) => q.searchItemId));
        const items = this.tabItems();
        const on = Object.keys(items).filter((key) => active.has(items[key].id));
        this.state.active = on.length === 1 ? on[0] : false;
    }

    selectTab(key) {
        if ((key || false) === this.state.active) {
            return;
        }
        const searchModel = this.env.searchModel;
        const items = this.tabItems();
        const ids = new Set(Object.values(items).map((item) => item.id));
        searchModel.query = searchModel.query.filter((q) => !ids.has(q.searchItemId));
        if (key && items[key]) {
            searchModel.toggleSearchItem(items[key].id);
        } else {
            // No group is -1: this only tells the view the query changed, as toggling does.
            searchModel.deactivateGroup(-1);
        }
    }

    async open(card) {
        const action = await this.orm.call("hr.job", "action_retail_jobs_board_open", [card.key]);
        // The server's own action, read through orm.call: its help comes as a plain string, which
        // the list shows as raw tags. Loaded by id, Odoo marks it up itself.
        if (action && action.help) {
            action.help = markup(action.help);
        }
        if (action) {
            this.action.doAction(action);
        }
    }
}

export class RetailJobsKanbanController extends KanbanController {
    static template = "ar_recruitment.JobsKanbanController";
    static components = { ...KanbanController.components, RetailJobsBoard };
}

registry.category("views").add("retail_jobs_kanban", {
    ...RecruitmentKanbanView,
    Controller: RetailJobsKanbanController,
});
