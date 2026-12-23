import { Component, onWillUnmount, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

/**
 * A link copied in one press, and seen to be copied: the button turns green,
 * its icon becomes a tick and it says so for two seconds. The stock "Share Job" button only
 * flashed a notification in the corner, which HR missed and pressed again.
 */
export class RetailCopyLink extends Component {
    static template = "ar_recruitment.CopyLink";
    static props = {
        url: { type: String, optional: true },
        label: { type: String, optional: true },
        icon: { type: String, optional: true },
        small: { type: Boolean, optional: true },
    };

    setup() {
        this.state = useState({ copied: false, failed: false });
        onWillUnmount(() => browser.clearTimeout(this.timer));
    }

    get label() {
        return this.props.label || _t("Copy link");
    }

    async copy(ev) {
        ev.stopPropagation();
        if (!this.props.url) {
            return;
        }
        try {
            await browser.navigator.clipboard.writeText(this.props.url);
            this.state.failed = false;
        } catch {
            // No clipboard outside https or when the browser refuses it: show the link to copy.
            this.state.failed = true;
        }
        this.state.copied = !this.state.failed;
        browser.clearTimeout(this.timer);
        this.timer = browser.setTimeout(() => {
            this.state.copied = false;
            this.state.failed = false;
        }, this.state.failed ? 6000 : 2000);
    }
}

export class RetailCopyLinkField extends Component {
    static template = "ar_recruitment.CopyLinkField";
    static components = { RetailCopyLink };
    static props = { ...standardFieldProps };
}

registry.category("fields").add("rc_copy_link", {
    component: RetailCopyLinkField,
    supportedTypes: ["char"],
});
