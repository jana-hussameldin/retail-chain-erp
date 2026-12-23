import { Component, onWillStart, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { TasksBar } from "./components/tasks_bar";
import { Zaki, useZaki } from "./components/zaki";

/**
 * My Tasks: what waits on the person, then one big button per
 * thing they do -- each opening the screen that already exists for it, with its own filters and
 * permissions. Nothing here decides anything; it only puts the doors where they can be seen.
 */
export class RetailBranchHome extends Component {
    static template = "retail_dashboard.BranchHome";
    static components = { TasksBar, Zaki };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.badge = useService("retail_task_badge");
        this.state = useState({
            loading: true, user: "", title: "", tiles: [], tasks: [], hr: null,
            // HR's employee search: what was typed, and who it found.
            term: "", found: [], searched: false,
            // Odoo's browser object always has the key, so "in" proved nothing: Safari on an
            // iPhone, before the app is installed, has no Notification at all and the screen died.
            notify: browser.Notification ? browser.Notification.permission : "unsupported",
        });
        // Zaki reads the cards here as on the board.
        this.zaki = useZaki({ name: () => this.state.user || "" });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        try {
            Object.assign(this.state, await this.orm.call("retail.task.board", "fetch_home", []));
            this.badge.show(this.state.tasks);
        } finally {
            this.state.loading = false;
        }
    }

    /**
     * Phone notifications need the person's own yes, given by a tap: the browser refuses to ask
     * otherwise, and nobody had found where Odoo asks. Once granted, the page reloads and mail's
     * web client registers this device, so reminders and messages reach the phone itself.
     */
    async enableNotifications() {
        if (!browser.Notification) {
            this.state.notify = "unsupported";
            return;
        }
        this.state.notify = await browser.Notification.requestPermission();
        if (this.state.notify === "granted") {
            browser.location.reload();
        }
    }

    open(tile) {
        return this.action.doAction(tile.xmlid, { additionalContext: tile.context || {} });
    }

    // ------------------------------------------------------------------ Zaki on every box

    /**
     * The pointer resting on any box of My Tasks -- a big button or one of today's figures -- has
     * Zaki read it, as the task cards and the board's figures («اي كارت او اي
     * مربع في مهامي يقول عليه نفس اللي بيظهر لما اقف على الكروت»).
     */
    zakiRest(key, box, open, ev) {
        if (ev.pointerType !== "mouse") {
            return;
        }
        this.zaki.rest(key, () => ({
            title: _t("Zaki · %(card)s", { card: box.label }),
            text: box.how || _t("A click opens the rows behind this figure."),
            mood: null,
            offer: { question: _t("Shall I show you what it counts?"), label: _t("Yes, show me"), open },
        }));
    }

    zakiLeave(key) {
        this.zaki.leave(key);
    }

    /** Waits for a pause in the typing, so a name is one search and not one per letter. */
    onFind(ev) {
        this.state.term = ev.target.value;
        clearTimeout(this.findTimer);
        this.findTimer = setTimeout(() => this.find(), 250);
    }

    async find() {
        const term = this.state.term.trim();
        if (term.length < 2) {
            Object.assign(this.state, { found: [], searched: false });
            return;
        }
        const found = await this.orm.call("retail.task.board", "retail_home_find", [term]);
        // A slower answer to an older term must not overwrite the newer one.
        if (term === this.state.term.trim()) {
            Object.assign(this.state, { found, searched: true });
        }
    }

    openRecord(model, id) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }
}

registry.category("actions").add("retail_branch_home", RetailBranchHome);
