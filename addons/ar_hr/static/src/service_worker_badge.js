
// Retail Chain: the number on the app icon is what waits on the person -- their tasks -- not the
// count of unread chat messages Odoo keeps there. The reminders are chat messages too, so Odoo's
// count grew by one every half hour whether anything new was waiting or not. Appended to Odoo's
// service worker (ar_hr/controllers/webmanifest.py), so every name here is prefixed: the other
// parts share one scope. Odoo's own push handler raises its counter half a second after a push
// arrives; this one runs after it and leaves the tasks count on the icon. The count is kept in the
// Cache API, which the service worker and the page can both reach, so a push that carries no count
// (a colleague's message) restores the last one instead.
const RETAIL_BADGE_CACHE = "retail-badge";
const RETAIL_BADGE_KEY = "/retail/badge";
const RETAIL_BADGE_AFTER_ODOO_MS = 1000;

async function retailReadBadge() {
    const cache = await caches.open(RETAIL_BADGE_CACHE);
    const response = await cache.match(RETAIL_BADGE_KEY);
    return response ? Number(await response.text()) || 0 : null;
}

async function retailShowBadge(count) {
    const cache = await caches.open(RETAIL_BADGE_CACHE);
    await cache.put(RETAIL_BADGE_KEY, new Response(String(count)));
    if (count > 0) {
        await navigator.setAppBadge?.(count);
    } else {
        await navigator.clearAppBadge?.();
    }
}

self.addEventListener("push", (event) => {
    let count;
    try {
        count = event.data?.json()?.options?.data?.retail_badge;
    } catch {
        count = undefined;
    }
    event.waitUntil(
        new Promise((resolve) => setTimeout(resolve, RETAIL_BADGE_AFTER_ODOO_MS)).then(
            async () => {
                const known = Number.isInteger(count) ? count : await retailReadBadge();
                if (known !== null) {
                    await retailShowBadge(known);
                }
            }
        )
    );
});
