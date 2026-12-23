import { Store } from "@mail/core/common/store_service";
import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";
import { patch } from "@web/core/utils/patch";

// The number on the installed app's icon is the person's waiting tasks, the same count the service
// worker sets from a push: see service_worker_badge.js. Refreshed when the app opens, when it comes
// back to the front, and every few minutes while it is open.
const BADGE_CACHE = "retail-badge";
const BADGE_KEY = "/retail/badge";
const REFRESH_MS = 5 * 60 * 1000;
// The home screen fetches the same tasks as it opens, and asking twice at once doubled the slowest
// call of the start-up. The first count waits for the home screen to hand its tasks over, and is
// fetched here only if no screen did.
const FIRST_REFRESH_MS = 15 * 1000;
// The icon is one for the whole browser, so one tab counting is enough: every open tab asked every
// five minutes. The count itself is never cached -- each refresh that does run counts afresh --
// only the asking is shared between the tabs.
const LAST_COUNTED_KEY = "retail_badge_counted_at";

function countedRecently() {
    try {
        const at = Number(browser.localStorage.getItem(LAST_COUNTED_KEY));
        return Date.now() - at < REFRESH_MS - FIRST_REFRESH_MS;
    } catch {
        return false;
    }
}

function markCounted() {
    try {
        browser.localStorage.setItem(LAST_COUNTED_KEY, String(Date.now()));
    } catch {
        // Private window or storage blocked: every tab counts, as before.
    }
}

async function showBadge(count) {
    try {
        // Odoo's `browser` wraps neither `caches` nor `document`: the globals, guarded.
        const cache = typeof caches !== "undefined" ? await caches.open(BADGE_CACHE) : null;
        await cache?.put(BADGE_KEY, new Response(String(count)));
        if (count > 0) {
            await browser.navigator.setAppBadge?.(count);
        } else {
            await browser.navigator.clearAppBadge?.();
        }
    } catch {
        // A browser without the Badging API, or a page not served over https: nothing to show.
    }
}

export const taskBadgeService = {
    dependencies: ["orm"],
    start(env, { orm }) {
        // Nothing here may stop the web client from starting: it is a number on an icon.
        let shown = false;
        const show = (tasks) => {
            shown = true;
            markCounted();
            return showBadge(tasks.reduce((total, task) => total + task.count, 0));
        };
        const refresh = async () => {
            try {
                await show(await orm.silent.call("retail.task.board", "fetch_tasks", []));
            } catch {
                // Offline, or signed out mid-way: the icon keeps its last number.
            }
        };
        browser.setTimeout(() => shown || refresh(), FIRST_REFRESH_MS);
        browser.setInterval(() => {
            if (!countedRecently()) {
                refresh();
            }
        }, REFRESH_MS);
        // Back to the front counts again only when no tab has counted for a while: every switch
        // back to the app asked the server anew, 458 times a day.
        document.addEventListener("visibilitychange", () => {
            if (document.visibilityState === "visible" && !countedRecently()) {
                refresh();
            }
        });
        return { refresh, show };
    },
};

registry.category("services").add("retail_task_badge", taskBadgeService);

// Odoo writes its unread-message count on the icon whenever the chat updates; here the icon is
// the tasks', so that write is left out and the unread count stays in the chat where it belongs.
patch(Store.prototype, {
    updateAppBadge() {},
});
