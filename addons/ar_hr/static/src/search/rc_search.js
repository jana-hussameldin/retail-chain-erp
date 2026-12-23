import { Component, onWillUnmount, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { KeepLast } from "@web/core/utils/concurrency";
import { useAutofocus, useService } from "@web/core/utils/hooks";
import { debounce } from "@web/core/utils/timing";
import { computeAppsAndMenuItems } from "@web/webclient/menus/menu_helpers";

// One search: Ctrl+K anywhere opens one box that finds the people on the server (retail.search,
// with the reader's own rights) and the screens of the menu here, under their headings, in this
// order. The sales are searched for on the Smart Sales screen alone.
const ORDER = ["employees", "screens"];
const SCREEN_ROWS = 5;

export class GhSearch extends Component {
    static template = "ar_hr.GhSearch";
    static components = { Dialog };
    static props = { close: Function };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.menu = useService("menu");
        this.command = useService("command");
        this.state = useState({ term: "", groups: [], active: 0, loading: false, searched: "" });
        this.keepLast = new KeepLast();
        // On a phone too: the magnifier was tapped to type.
        useAutofocus({ mobile: true });
        this.search = debounce(this.search.bind(this), 200);
        onWillUnmount(() => this.search.cancel());
    }

    get rows() {
        return this.state.groups.flatMap((group) => group.rows);
    }

    onInput(ev) {
        this.state.term = ev.target.value;
        this.search();
    }

    async search() {
        const term = this.state.term.trim();
        if (!term) {
            this.state.groups = [];
            this.state.searched = "";
            return;
        }
        this.state.loading = true;
        try {
            const found = await this.keepLast.add(
                this.orm.silent.call("retail.search", "search_everything", [term])
            );
            const groups = [...found, this.screens(term)].filter((group) => group.rows.length);
            groups.sort((a, b) => ORDER.indexOf(a.key) - ORDER.indexOf(b.key));
            this.state.groups = groups;
            this.state.active = 0;
            this.state.searched = term;
        } finally {
            this.state.loading = false;
        }
    }

    /** The menu's screens whose name holds every word typed: nothing Odoo's Ctrl+K found is lost.
     * Every word, not Odoo's fuzzy match, which read «زيت» into the leave balances. */
    screens(term) {
        const { apps, menuItems } = computeAppsAndMenuItems(this.menu.getMenuAsTree("root"));
        const words = term.toLowerCase().split(/\s+/).filter(Boolean);
        const found = [...apps, ...menuItems]
            .filter((menu) => {
                const name = (menu.parents ? `${menu.parents} / ${menu.label}` : menu.label).toLowerCase();
                return words.every((word) => name.includes(word));
            })
            .slice(0, SCREEN_ROWS);
        return {
            key: "screens",
            label: _t("Screens"),
            rows: found.map((menu) => ({ title: menu.label, sub: menu.parents || "", icon: "fa-th-large", menu })),
        };
    }

    onKeydown(ev) {
        const count = this.rows.length;
        if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
            ev.preventDefault();
            if (count) {
                const step = ev.key === "ArrowDown" ? 1 : count - 1;
                this.state.active = (this.state.active + step) % count;
            }
        } else if (ev.key === "Enter") {
            ev.preventDefault();
            this.open(this.rows[this.state.active]);
        }
    }

    open(row) {
        if (!row) {
            return;
        }
        this.props.close();
        if (row.menu) {
            this.menu.selectMenu(row.menu);
        } else if (row.action) {
            this.action.doAction(row.action);
        }
    }

    /** Odoo's own palette, for its commands, behind a link now that Ctrl+K opens this box. */
    openOdooCommands() {
        this.props.close();
        this.command.openMainPalette();
    }
}

export class GhSearchButton extends Component {
    static template = "ar_hr.GhSearchButton";
    static props = {};

    setup() {
        this.ghSearch = useService("rc_search");
    }
}

export const ghSearchService = {
    // After the command service, so this Ctrl+K is the one heard (the newest registration wins).
    dependencies: ["dialog", "hotkey", "command"],
    start(env, { dialog, hotkey }) {
        let close = null;
        const open = () => {
            if (!close) {
                close = dialog.add(GhSearch, {}, { onClose: () => (close = null) });
            }
        };
        hotkey.add("control+k", open, { bypassEditableProtection: true, global: true });
        return { open };
    },
};

registry.category("services").add("rc_search", ghSearchService);
// A phone has no Ctrl+K: the magnifier in the top bar opens the same box.
registry.category("systray").add("ar_hr.rc_search", { Component: GhSearchButton }, { sequence: 100 });
