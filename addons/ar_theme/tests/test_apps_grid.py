"""The full-screen apps grid (OCA web_responsive): it opens, and neither its icons nor its search
name a menu the person cannot open."""
from odoo.tests import HttpCase, new_test_user, tagged

GRID = """
    (async () => {
        const until = async (what, found) => {
            for (let i = 0; i < 100; i++) {
                const value = found();
                if (value) return value;
                await new Promise((resolve) => setTimeout(resolve, 200));
            }
            throw new Error(what);
        };
        // The first screen closes the grid when it finishes loading.
        await until("the screen never loaded", () => document.querySelector(".o_list_view"));
        const button = await until("no apps button", () =>
            document.querySelector(".o_grid_apps_menu__button"));
        if (document.querySelector(".o_menu_systray .fa-tint")) {
            throw new Error("the grid's preferences icon is in the top bar");
        }
        button.click();
        await until("the grid did not open", () =>
            document.querySelector(".app-menu-container .o-app-menu-item"));
        const icons = document.querySelector(".o-app-menu-list").textContent;
        if (!icons.includes("Grid Open App")) throw new Error("an app is missing: " + icons);
        if (icons.includes("Grid Closed App")) throw new Error("an app they cannot open is shown");
        const input = document.querySelector(".app-menu-container input");
        input.value = "Grid";
        input.dispatchEvent(new Event("input", { bubbles: true }));
        const found = await until("the search found nothing", () =>
            [...document.querySelectorAll(".search-item")].map((el) => el.textContent).join("|"));
        if (!found.includes("Grid Open Screen")) throw new Error("a screen is missing: " + found);
        if (found.includes("Closed")) throw new Error("the search names a closed menu: " + found);
        console.log("test successful");
    })().catch((error) => console.error(error.message));
"""


@tagged('post_install', '-at_install')
class TestAppsGrid(HttpCase):

    def test_the_grid_and_its_search_show_only_what_the_person_may_open(self):
        action = self.env['ir.actions.act_window'].create({
            'name': "Grid Screen", 'res_model': 'res.partner', 'view_mode': 'list'})
        managers = self.env.ref('base.group_system')
        Menu = self.env['ir.ui.menu']
        app = Menu.create({'name': "Grid Open App"})
        reference = 'ir.actions.act_window,%d' % action.id
        Menu.create([
            {'name': "Grid Open Screen", 'parent_id': app.id, 'action': reference},
            {'name': "Grid Closed Screen", 'parent_id': app.id, 'action': reference,
             'group_ids': managers.ids},
            {'name': "Grid Closed App", 'action': reference, 'group_ids': managers.ids},
        ])
        new_test_user(self.env, login='rc_grid_user', groups='base.group_user')
        # New menus empty the server's caches, and the browser gives up on a page after 20 seconds.
        self.authenticate('rc_grid_user', 'rc_grid_user')
        url = '/odoo/action-%d' % action.id
        self.url_open(url, timeout=120)
        self.browser_js(url, GRID, login='rc_grid_user')
