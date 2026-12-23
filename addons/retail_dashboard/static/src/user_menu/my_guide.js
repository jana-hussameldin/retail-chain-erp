import { _t } from "@web/core/l10n/translation";
import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";

/**
 * «دليلي»: the person's own welcome page, the one his printed sheet opens,
 * reachable from inside the system too. A new tab, so the guide sits beside the screen it
 * explains instead of replacing it.
 */
function myGuideItem(env) {
    return {
        type: "item",
        id: "retail_my_guide",
        description: _t("My Guide"),
        href: "/welcome/me",
        callback: () => {
            browser.open("/welcome/me", "_blank");
        },
        sequence: 25,
    };
}

registry.category("user_menuitems").add("retail_my_guide", myGuideItem);
