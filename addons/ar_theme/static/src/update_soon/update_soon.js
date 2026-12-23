import { Component, reactive, useEffect, useRef, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { session } from "@web/session";

// A bar across the top of every screen for the minutes before an update starts. The deploy
// announces it (models/retail_update_notice.py); the pages already open hear it over the bus, a
// page opened in between reads it from the session. It says when, counts down, and asks for work to
// be saved; once the minute has come it says the update is starting, and then the maintenance
// notice takes over. The server sends seconds left, not a time of day, so the count is right on a
// workstation whose clock is not. The bar ends itself: nothing has to be sent to take it down.
const { DateTime } = luxon;
const GRACE = 120;
const DISMISSED = "retail_update_soon_dismissed";

export const updateSoon = reactive({ id: null, deadline: 0 });

function dismissed() {
    try {
        return browser.sessionStorage.getItem(DISMISSED);
    } catch {
        return null;
    }
}

/** What the server said: `{id, left}` while an update is announced, else false. */
export function takeNotice(notice) {
    if (!notice || notice.left < -GRACE || notice.id === dismissed()) {
        updateSoon.id = null;
        return;
    }
    updateSoon.deadline = Date.now() + notice.left * 1000;
    updateSoon.id = notice.id;
}

export class UpdateSoonBanner extends Component {
    static template = "ar_theme.UpdateSoonBanner";
    static props = {};

    setup() {
        this.notice = useState(updateSoon);
        this.state = useState({ now: Date.now() });
        this.bar = useRef("bar");
        // Ticks only while the bar is up: no timer runs on a screen with nothing to say.
        useEffect(
            (id) => {
                if (!id) {
                    return;
                }
                const timer = browser.setInterval(() => {
                    this.state.now = Date.now();
                    if (this.left < -GRACE) {
                        this.notice.id = null;
                    }
                }, 1000);
                return () => browser.clearInterval(timer);
            },
            () => [this.notice.id]
        );
        // The bar is fixed to the top, so the screen under it is pushed down by its height,
        // whatever that is on this width (update_soon.scss).
        useEffect(() => {
            const height = this.bar.el ? this.bar.el.offsetHeight : 0;
            document.body.classList.toggle("rc-update-soon-on", Boolean(height));
            document.body.style.setProperty("--rc-update-soon-height", `${height}px`);
        });
    }

    get left() {
        return Math.round((this.notice.deadline - this.state.now) / 1000);
    }

    get message() {
        if (this.left <= 0) {
            return _t("The update is starting now and takes a few minutes.");
        }
        // The digits the rest of the system shows, whatever the language.
        const time = DateTime.fromMillis(this.notice.deadline)
            .reconfigure({ numberingSystem: "latn" })
            .toLocaleString(DateTime.TIME_SIMPLE);
        // A phone has room for one line of it: the long sentence took a fifth of the screen.
        if (this.env.isSmall) {
            return _t("Update at %(time)s. Save your work.", { time });
        }
        return _t(
            "The system will be updated at %(time)s for a few minutes. Save your work before then.",
            { time }
        );
    }

    get countdown() {
        const minutes = Math.floor(this.left / 60);
        const seconds = String(this.left % 60).padStart(2, "0");
        return _t("%(time)s left", { time: `${minutes}:${seconds}` });
    }

    dismiss() {
        try {
            browser.sessionStorage.setItem(DISMISSED, this.notice.id);
        } catch {
            // No storage (private window): it is gone for this page, which is what was asked.
        }
        this.notice.id = null;
    }
}

registry.category("main_components").add("retail_update_soon", { Component: UpdateSoonBanner });

export const updateSoonService = {
    dependencies: ["bus_service"],
    start(env, { bus_service }) {
        takeNotice(session.retail_update_soon);
        bus_service.subscribe("retail_update_soon", takeNotice);
        bus_service.start();
    },
};

registry.category("services").add("retail_update_soon", updateSoonService);
