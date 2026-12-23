import { registry } from "@web/core/registry";
// Imported so its items are in the registry before they are taken out of it.
import "@web/webclient/user_menu/user_menu_items";

// They lead to odoo.com, outside the company's own system.
const menu = registry.category("user_menuitems");
for (const key of ["documentation", "support", "odoo_account"]) {
    if (menu.contains(key)) {
        menu.remove(key);
    }
}
