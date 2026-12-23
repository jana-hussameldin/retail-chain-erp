import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { KeyNotFoundError, registry } from "@web/core/registry";

// A page left open across a deploy keeps the scripts it loaded, while every screen it opens
// afterwards comes from the new server. Odoo's own "page out of date" notice only fires when the
// server rebuilds its bundles at runtime, never after an upgrade. So a screen asking for something
// the loaded scripts do not have is taken for what it nearly always is -- an old page -- and the
// page reloads itself once, onto the new scripts. A second miss within a minute is a real fault and
// is shown as one.
const RELOADED_AT = "retail_stale_assets_reloaded_at";
const RELOAD_WINDOW = 60 * 1000;

export function isStaleAssetsError(error) {
    for (let cause = error; cause; cause = cause.cause) {
        if (cause instanceof KeyNotFoundError) {
            return true;
        }
    }
    return false;
}

function staleAssetsHandler(env, error, originalError) {
    if (!isStaleAssetsError(originalError) && !isStaleAssetsError(error)) {
        return false;
    }
    let last = 0;
    try {
        last = Number(browser.sessionStorage.getItem(RELOADED_AT)) || 0;
    } catch {
        // No storage (private window): reload anyway, the guard is only against a loop.
    }
    if (Date.now() - last < RELOAD_WINDOW) {
        return false;
    }
    try {
        browser.sessionStorage.setItem(RELOADED_AT, String(Date.now()));
    } catch {
        // See above.
    }
    env.services.notification?.add(_t("The system was updated. Opening the new version…"), {
        type: "info",
    });
    browser.setTimeout(() => browser.location.reload(), 800);
    return true;
}

registry.category("error_handlers").add("retail_stale_assets", staleAssetsHandler, {
    sequence: 1,
});
