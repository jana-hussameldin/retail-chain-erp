import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { MODEL, SmartSales } from "./smart_sales";

// The receipt check and the search: a till receipt looked up in the mirror, and items,
// suppliers and branches found as one types.

patch(SmartSales.prototype, {
    // ------------------------------------------------------------------ the receipt check

    get checkDay() {
        return this.state.check.day ? luxon.DateTime.fromISO(this.state.check.day) : false;
    },

    setCheckDay(value) {
        this.state.check.day = value ? value.toISODate() : "";
    },

    /** Looks as one types, once the typing stops: a request a letter would ask the mirror nine times for «لحم بلدي». */
    searchSoon() {
        clearTimeout(this.searchTimer);
        const term = (this.state.searchTerm || "").trim();
        if (term.length < 2) {
            this.state.searchResults = null;
            return;
        }
        this.searchTimer = setTimeout(() => this.searchItems(), 350);
    },

    async searchItems() {
        clearTimeout(this.searchTimer);
        const term = (this.state.searchTerm || "").trim();
        if (!term) { this.state.searchResults = null; return; }
        try {
            // The page's period and branches: an item found opens over the same days as the page.
            const found = await this.orm.call(MODEL, "search_items", [
                term,
                { ...this.state.filters, branch_ids: [...this.state.filters.branch_ids] },
            ]);
            // An answer to a term already typed over is dropped: the slower request must not win.
            if ((this.state.searchTerm || "").trim() === term) {
                this.state.searchResults = found;
            }
        } catch (error) {
            this.state.searchResults = { title: _t("Search error"), groups: [] };
        }
    },

    mergedLabel(hit) {
        return _t("%(count)s items merged", { count: hit.merged });
    },

    clearSearch() {
        clearTimeout(this.searchTimer);
        this.state.searchTerm = "";
        this.state.searchResults = null;
    },

    async checkInvoice() {
        const check = this.state.check;
        check.error = null;
        check.result = null;
        try {
            check.result = await this.orm.call(MODEL, "check_invoice", [{
                branch_id: check.branch_id ? Number(check.branch_id) : false,
                day: check.day,
                doc_no: check.doc_no,
                amount: check.amount,
            }]);
        } catch (error) {
            check.error = (error.data && error.data.message) || error.message;
        }
    },
});
