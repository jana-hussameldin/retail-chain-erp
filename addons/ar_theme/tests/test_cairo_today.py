"""«الشهر الحالي» on the 21st after midnight: a search filter's context_today
is the user's own today, not UTC's, so the first three hours of a Cairo day are not yesterday."""
from odoo.tests import HttpCase, tagged

CHECK = """
    (async () => {
        const started = Date.now();
        while (!(odoo.loader.modules.get("@web/core/py_js/py") && window.luxon)) {
            if (Date.now() - started > 20000) {
                console.error("the web client never loaded");
                return;
            }
            await new Promise((resolve) => setTimeout(resolve, 200));
        }
        const py = odoo.loader.modules.get("@web/core/py_js/py");
        const today = py.evaluateExpr("context_today().strftime('%Y-%m-%d')");
        const own = luxon.DateTime.local().toISODate();
        if (today === own) {
            console.log("test successful");
        } else {
            console.error(`context_today() is ${today}, the user's today is ${own}`);
        }
    })();
"""


@tagged('post_install', '-at_install')
class TestCairoToday(HttpCase):

    def test_a_filters_today_is_the_users_today(self):
        # Two hours ahead of UTC at least, so a UTC date and the user's date differ near midnight
        # in one of them; the check holds whichever hour CI runs at.
        self.env.ref('base.user_admin').tz = 'Asia/Tokyo'
        self.browser_js('/odoo', CHECK, login='admin')
