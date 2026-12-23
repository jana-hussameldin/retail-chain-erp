import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { cookie } from "@web/core/browser/cookie";
import { useService } from "@web/core/utils/hooks";
import { switchColorScheme } from "./color_scheme_menu";

/**
 * The same switch as the one in the user menu, as an icon in the top bar.
 *
 * It began as a menu entry only, and after the release nobody found it: an entry two clicks deep
 * behind the avatar reads as "there is no dark mode". The button on the dashboard that people
 * were used to sat in plain view, so this one does too.
 */
export class ColorSchemeSwitch extends Component {
    static template = "ar_theme.ColorSchemeSwitch";
    static props = {};

    setup() {
        this.orm = useService("orm");
    }

    get dark() {
        return cookie.get("color_scheme") === "dark";
    }

    get title() {
        return this.dark ? _t("Light mode") : _t("Dark mode");
    }

    toggle() {
        return switchColorScheme(this.orm, this.dark ? "light" : "dark");
    }
}

registry
    .category("systray")
    .add("ar_theme.color_scheme", { Component: ColorSchemeSwitch }, { sequence: 3 });
