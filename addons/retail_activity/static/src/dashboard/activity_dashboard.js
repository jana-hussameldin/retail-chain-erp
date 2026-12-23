import { registry } from "@web/core/registry";
import { KpiCard } from "@retail_dashboard/components/kpi_card";
import { ActivityScreen } from "../screen";
import { KIND_ICONS, initials, sinceWhen, timeOnly } from "../utils";

/**
 * The owner's one screen for "is the system being used, and by whom" (models/
 * activity_dashboard.py). Built from the main board's own parts -- the top bar with its periods,
 * the month card, the hero ring and figures, the KPI cards with their move against the period
 * before -- so it reads as one more screen of the same system. Every figure opens what it counted.
 */
export class RetailActivityDashboard extends ActivityScreen {
    static template = "retail_activity.Dashboard";
    static components = { ...ActivityScreen.components, KpiCard };

    setup() {
        super.setup();
        Object.assign(this, { initials, sinceWhen, timeOnly });
    }

    fetch(filters) {
        return this.orm.call("retail.activity.dashboard", "get_overview", [filters]);
    }

    get ring() {
        const rate = this.state.data.hero.rate || 0;
        return `conic-gradient(var(--rc-good) ${rate * 3.6}deg, var(--rc-ring-rest) 0deg)`;
    }

    openCard(card) {
        const log = "retail_activity.action_activity_event";
        if (card.id === "used") {
            this.openAccounts("all");
        } else if (card.id === "hours") {
            this.openList("retail_activity.action_activity_session");
        } else {
            this.openList(log, [["is_change", "=", true]]);
        }
    }

    mgmtStatusLabel(status) {
        return {
            online: "أونلاين", recent: "نشط", fading: "مؤخرًا", absent: "لا يتابع",
        }[status] || status;
    }

    kindIcon(kind) {
        return KIND_ICONS[kind] || "fa-circle";
    }

    openEvents() {
        this.openList("retail_activity.action_activity_event");
    }
}

registry.category("actions").add("retail_activity_dashboard", RetailActivityDashboard);
