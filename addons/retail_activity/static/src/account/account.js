import { registry } from "@web/core/registry";
import { ActivityScreen } from "../screen";
import { KIND_ICONS, exactWhen, hours, initials, sinceWhen, timeOnly } from "../utils";

const { DateTime } = luxon;

/**
 * One account in the period (models/activity_dashboard.py, get_account): what it did on each
 * screen, everything it did a day at a time, and its sessions («لازم يبقي كل
 * واحد ظاهر هو عمل اي»). Opened from any name on the usage screens, with their period.
 */
export class RetailActivityAccount extends ActivityScreen {
    static template = "retail_activity.Account";

    setup() {
        this.userId = this.props.action?.params?.user_id;
        super.setup();
        Object.assign(this, { exactWhen, hours, initials, sinceWhen, timeOnly });
    }

    fetch(filters) {
        return this.orm.call("retail.activity.dashboard", "get_account", [this.userId, filters]);
    }

    get title() {
        return this.state.data?.user?.name || "";
    }

    get ring() {
        const { days } = this.state.data.figures;
        const span = this.state.data.period.days || 1;
        const rate = Math.round((days / span) * 100);
        return { rate, style: `background: conic-gradient(var(--rc-good) ${rate * 3.6}deg, var(--rc-ring-rest) 0deg)` };
    }

    dayTitle(iso) {
        const day = DateTime.fromISO(iso).setLocale("ar");
        const today = DateTime.local().startOf("day");
        const diff = Math.round(today.diff(day.startOf("day"), "days").days);
        const name = day.reconfigure({ numberingSystem: "latn" }).toFormat("cccc d MMMM");
        return diff === 0 ? `اليوم · ${name}` : diff === 1 ? `أمس · ${name}` : name;
    }

    widthOf(row) {
        const top = Math.max(...this.state.data.did.map((r) => r.total), 1);
        return Math.round((row.total / top) * 100);
    }

    statusLabel(status) {
        return { online: "متصل الآن", active: "نشط", rare: "قليل الدخول", never: "لم يدخل" }[status];
    }

    kindIcon(kind) {
        return KIND_ICONS[kind] || "fa-circle";
    }

    device(text) {
        // The browser and the system out of a user agent, the two words a reader recognises.
        const browser = (text.match(/(Edg|Chrome|Firefox|Safari)\//) || [])[1];
        const system = (text.match(/(Windows|Android|iPhone|Mac OS X|Linux)/) || [])[1];
        const names = { Edg: "Edge", "Mac OS X": "Mac" };
        return [names[browser] || browser, names[system] || system].filter(Boolean).join(" · ") || "—";
    }

    openLog() {
        this.openList("retail_activity.action_activity_event", [["user_id", "=", this.userId]]);
    }
}

registry.category("actions").add("retail_activity_account", RetailActivityAccount);
