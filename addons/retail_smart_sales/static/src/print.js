import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { SmartSales } from "./smart_sales";

// Printing and sending the page: the report wizard, the PDF now, and the weekly mail.

patch(SmartSales.prototype, {
    // ------------------------------------------------------------------ printing

    print() {
        const p = this.period;
        this.action.doAction(this.state.printing.action, {
            additionalContext: {
                default_date_from: p && p.start,
                default_date_to: p && p.end,
                default_department_ids: [...this.state.filters.branch_ids],
            },
        });
    },

    // The page as it is on screen, every table a sheet of one workbook.
    async excel() {
        if (this.state.exporting) {
            return;
        }
        this.state.exporting = true;
        try {
            const action = await this.orm.call(this.state.printing.model, this.state.printing.excel_method, [
                this.state.page,
                { ...this.state.filters, branch_ids: [...this.state.filters.branch_ids] },
                this.page.title,
            ]);
            await this.action.doAction(action);
        } finally {
            this.state.exporting = false;
        }
    },

    // Every administrator gets a PDF in their chat, so it is asked once and runs once: a second click
    // while the first is still rendering would only render it all again.
    // `week`: the weekly report of the last full week, Saturday to Friday, instead of yesterday's.
    sendNow(week = false) {
        if (this.state.sending) {
            return;
        }
        this.dialog.add(ConfirmationDialog, {
            title: _t("Send now"),
            body: week
                ? _t("Send the weekly report of the last full week, Saturday to Friday, to every administrator's chat now?")
                : _t("Send yesterday's sales report to every administrator's chat now?"),
            confirmLabel: _t("Send"),
            confirm: () => {
                this.send(week ? this.state.printing.week_method : this.state.printing.send_method);
            },
            cancel: () => {},
        });
    },

    async send(method = this.state.printing.send_method) {
        if (this.state.sending) {
            return;
        }
        this.state.sending = true;
        try {
            const result = await this.orm.call(this.state.printing.model, method, []);
            this.notification.add(...this.sentNotice(result));
        } finally {
            this.state.sending = false;
        }
    },

    /**
     * What the send told the server: {sent, recipients}, or a bare true/false from a Reports app that
     * predates the count. A failure for one administrator is logged and the others still get theirs,
     * so only the count says whether anybody did.
     */
    sentNotice(result) {
        if (result === true) {
            return [_t("Sent to every administrator's chat."), { type: "success" }];
        }
        const sent = (result && result.sent) || 0;
        if (!sent) {
            return [_t("Nobody received it: the report could not be sent. The server log says why."), { type: "danger" }];
        }
        const recipients = result.recipients || sent;
        return [
            _t("Sent to %(sent)s of %(recipients)s administrators.", { sent, recipients }),
            { type: sent < recipients ? "warning" : "success" },
        ];
    },
});
