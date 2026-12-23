import { titleService } from "@web/core/browser/title_service";
import { Dialog } from "@web/core/dialog/dialog";
import {
    ErrorDialog,
    RedirectWarningDialog,
    RPCErrorDialog,
    WarningDialog,
} from "@web/core/errors/error_dialogs";
import { patch } from "@web/core/utils/patch";

/**
 * The product's name in the web client.
 * The page title, the manifest and the report titles are server side, in
 * views/webclient_templates.xml and controllers/webmanifest.py.
 */
export const BRAND = "Retail";

/**
 * Odoo's error titles name it in the language they are shown in ("Odoo Server Error", "حطأ في
 * خادم أودو"), so the name is swapped inside the translated text rather than each title being
 * written and translated again here. "بأودو" ("خطأ بأودو") reads as "في" before a Latin word.
 */
export function rebrand(text) {
    if (!text) {
        return text;
    }
    return String(text).replace(/(ب)?أودو|\bOdoo\b/g, (match, bi) => (bi ? `في ${BRAND}` : BRAND));
}

// Odoo writes "Odoo" on the tab whenever nothing names it: before the first action loads, and
// on the screens that clear the title. The service keeps its title in a closure, so its two
// setters are wrapped instead of the default being replaced.
patch(titleService, {
    start() {
        const service = super.start(...arguments);
        for (const name of ["setParts", "setCounters"]) {
            const original = service[name];
            service[name] = (...args) => {
                original(...args);
                if (!Object.keys(service.getParts()).length) {
                    document.title = rebrand(document.title);
                }
            };
        }
        return service;
    },
});

// The heading of any dialog opened without a title of its own.
patch(Dialog, { defaultProps: { ...Dialog.defaultProps, title: BRAND } });

patch(ErrorDialog.prototype, {
    setup() {
        super.setup(...arguments);
        // The bold line over the technical details falls back to the class's own title.
        this.title = rebrand(this.title || this.constructor.title);
    },
});

patch(RPCErrorDialog.prototype, {
    inferTitle() {
        super.inferTitle(...arguments);
        this.title = rebrand(this.title);
    },
});

patch(WarningDialog.prototype, {
    inferTitle() {
        return rebrand(super.inferTitle(...arguments));
    },
});

patch(RedirectWarningDialog.prototype, {
    setup() {
        super.setup(...arguments);
        this.title = rebrand(this.title);
    },
});
