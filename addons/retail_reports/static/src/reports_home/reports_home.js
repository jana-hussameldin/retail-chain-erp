import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const ROOT = "retail_reports.menu_reports_root";

/**
 * The app's first page: every report this person may print, under its section (owner,
 * the app opened straight on the attendance report, and the others were hidden in the
 * top bar). Built from the menus themselves, which the server has already narrowed to the
 * person's groups, so it can never offer a report the menu would not.
 */
export class ReportsHome extends Component {
    static template = "retail_reports.ReportsHome";
    static props = ["*"];

    setup() {
        this.menus = useService("menu");
    }

    get sections() {
        const root = this.menus.getAll().find((menu) => menu.xmlid === ROOT);
        if (!root) {
            return [];
        }
        const tree = this.menus.getMenuAsTree(root.id);
        const sections = [];
        const loose = [];
        for (const child of tree.childrenTree) {
            const items = child.childrenTree.filter((item) => item.actionID);
            if (items.length) {
                sections.push({ id: child.id, name: child.name, items });
            } else if (child.actionID) {
                loose.push(child);
            }
        }
        if (loose.length) {
            sections.push({ id: "loose", name: "", items: loose });
        }
        return sections;
    }

    open(menu) {
        this.menus.selectMenu(menu);
    }
}

registry.category("actions").add("retail_reports_home", ReportsHome);
