import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { cookie } from "@web/core/browser/cookie";
import { browser } from "@web/core/browser/browser";

/**
 * Saves the scheme and reloads. Shared by the two places the switch lives -- the user menu here
 * and the icon in the top bar -- so they cannot drift into doing slightly different things.
 *
 * The page reloads after saving, and that is not avoidable: the stylesheet for the other scheme
 * is a different bundle, chosen while the page is rendered. Swapping it in place would mean
 * loading both and hoping nothing was compiled against the wrong one.
 *
 * The cookie is written here as well as on the server so the reload already knows the answer:
 * the server sets it on the next render, and without this the first paint after the click would
 * still be the old scheme.
 */
export async function switchColorScheme(orm, scheme) {
    await orm.call("res.users.settings", "retail_set_color_scheme", [scheme]);
    cookie.set("color_scheme", scheme, 365 * 24 * 3600);
    browser.location.reload();
}

/** The switch in the user menu beside Preferences. */
function colorSchemeItem(env) {
    const dark = cookie.get("color_scheme") === "dark";
    return {
        type: "item",
        id: "color_scheme",
        description: dark ? _t("Light mode") : _t("Dark mode"),
        callback: () => switchColorScheme(env.services.orm, dark ? "light" : "dark"),
        sequence: 35,
    };
}

registry.category("user_menuitems").add("color_scheme", colorSchemeItem);

// Exported for the sake of anything that needs to know without reading the cookie itself.
export function isDarkMode() {
    return cookie.get("color_scheme") === "dark" && Boolean(user.userId);
}
