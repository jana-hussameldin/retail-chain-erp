import { patch } from "@web/core/utils/patch";
import { CompanySelector } from "@web/webclient/switch_company_menu/switch_company_menu";

// A branch's name in the company switcher opens that branch alone; the checkboxes beside the names
// add more, and RETAIL opens every branch under it. Odoo's own name click kept every branch already
// ticked, so a branch ticked once stayed in every list after another branch was picked by name.
patch(CompanySelector.prototype, {
    switchCompany(mode, companyId) {
        if (mode === "loginto") {
            this.selectedCompaniesIds.splice(0, this.selectedCompaniesIds.length);
        }
        return super.switchCompany(mode, companyId);
    },
});
