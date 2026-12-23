"""A branch's name in the company switcher opens that branch alone: Odoo's own
name click kept every branch already ticked, so Dokki, ticked once, stayed in the attendance
days of whichever branch was picked after it."""
from odoo.tests import HttpCase, tagged

CHECK = """
    (async () => {
        const started = Date.now();
        while (!odoo.loader.modules.get("@web/webclient/switch_company_menu/switch_company_menu")) {
            if (Date.now() - started > 20000) {
                console.error("the web client never loaded");
                return;
            }
            await new Promise((resolve) => setTimeout(resolve, 200));
        }
        const { CompanySelector } = odoo.loader.modules.get("@web/webclient/switch_company_menu/switch_company_menu");
        const { user } = odoo.loader.modules.get("@web/core/user");
        const ids = user.allowedCompanies.map((c) => c.id);
        const [first, second, third] = %s;
        const selector = new CompanySelector({}, {});
        selector.apply = () => {};
        selector.selectedCompaniesIds = [first, second];
        selector.switchCompany("loginto", third);
        const byName = JSON.stringify(selector.selectedCompaniesIds);
        selector.switchCompany("toggle", first);
        const ticked = JSON.stringify([...selector.selectedCompaniesIds].sort((a, b) => a - b));
        if (!ids.includes(third)) {
            console.error(`the test's branch ${third} is not among the allowed ${ids}`);
        } else if (byName !== JSON.stringify([third])) {
            console.error(`picking a branch by name left ${byName}, expected only ${third}`);
        } else if (ticked !== JSON.stringify([first, third].sort((a, b) => a - b))) {
            console.error(`ticking a box gave ${ticked}, expected ${first} and ${third}`);
        } else {
            console.log("test successful");
        }
    })();
"""


@tagged('post_install', '-at_install')
class TestBranchNameOpensAlone(HttpCase):

    def test_a_branch_name_opens_that_branch_alone(self):
        admin = self.env.ref('base.user_admin')
        Company = self.env['res.company'].sudo()
        branches = Company.create([{'name': f"Switcher Branch {n}"} for n in (1, 2, 3)])
        admin.company_ids |= branches
        self.browser_js('/odoo', CHECK % branches.ids, login='admin')
