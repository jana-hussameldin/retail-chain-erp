import { browser } from "@web/core/browser/browser";
import { UncaughtPromiseError } from "@web/core/errors/error_service";
import { _t } from "@web/core/l10n/translation";
import { ConnectionLostError, rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";

// Somebody working while a release goes out. During a production upgrade nginx answers every
// request with 503 and the page deploy/server/maintenance.html. A person who opens the site gets
// that page; a person already inside got Odoo's, which reads as the system having gone down. Here
// the lost connection is looked at first: when what answers is the maintenance page, the notice
// says the system is being updated and that saved work is safe, and says so again when it is back.
// Any other lost connection keeps Odoo's wording. It takes Odoo's own handler's place (sequence 98)
// rather than adding a second notice beside it, and checks again every fifteen seconds at most:
// Odoo's handler backs off without a ceiling, and an update of a few minutes would be followed by a
// minute or two of a notice that is no longer true.
export const MAINTENANCE_MARK = "retail-maintenance";
const RETRY_FIRST = 2000;
const RETRY_MAX = 15000;

let closeNotice = null;

/** True when the server's answer is the maintenance page of a release, not a fault. */
export async function underMaintenance() {
    try {
        const response = await browser.fetch("/web/health", { cache: "no-store" });
        return response.status === 503 && (await response.text()).includes(MAINTENANCE_MARK);
    } catch {
        return false;
    }
}

function maintenanceNoticeHandler(env, error, originalError) {
    if (!(error instanceof UncaughtPromiseError) || !(originalError instanceof ConnectionLostError)) {
        return false;
    }
    if (closeNotice) {
        // Already said: several requests in flight fail together.
        return true;
    }
    closeNotice = () => {};
    underMaintenance().then((updating) => {
        closeNotice = env.services.notification.add(
            updating
                ? _t(
                      "The system is being updated and will be back in a few minutes. Everything already saved is safe."
                  )
                : _t("Connection lost. Trying to reconnect..."),
            { sticky: true, type: updating ? "info" : "warning" }
        );
        let delay = RETRY_FIRST;
        browser.setTimeout(function checkAgain() {
            rpc("/web/webclient/version_info", {})
                .then(() => {
                    closeNotice();
                    closeNotice = null;
                    env.services.notification.add(
                        updating
                            ? _t("The system is back. Carry on.")
                            : _t("Connection restored. You are back online."),
                        { type: "info" }
                    );
                })
                .catch(() => {
                    delay = Math.min(RETRY_MAX, delay * 1.5 + 500 * Math.random());
                    browser.setTimeout(checkAgain, delay);
                });
        }, delay);
    });
    return true;
}

registry.category("error_handlers").add("retail_maintenance_notice", maintenanceNoticeHandler, {
    sequence: 97,
});
