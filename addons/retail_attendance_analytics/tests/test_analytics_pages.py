from odoo.tests import HttpCase, tagged

# Polls rather than waiting a fixed time: the page is ready when the cards are drawn, and a chart
# grid that never arrives has to fail the test instead of passing on an empty screen.
RENDERED = """
    const started = Date.now();
    (function check() {
        const body = document.querySelector(".ga_analytics .ga_body");
        if (body && body.querySelector(".ga_kpi") && !body.classList.contains("ga_reloading")) {
            console.log("test successful");
        } else if (Date.now() - started > 30000) {
            console.error("the analytics page never finished rendering");
        } else {
            setTimeout(check, 200);
        }
    })();
"""


@tagged('post_install', '-at_install')
class TestAnalyticsPages(HttpCase):
    """Every page opens in a real browser without a JavaScript error.

    The Python tests prove the figures; they cannot see a template that fails to compile or a
    chart option Chart.js rejects, and either one leaves a blank page with the error only in the
    browser console.
    """

    def test_every_page_renders_in_the_browser(self):
        for page in ('overview', 'punches', 'attendance', 'overtime', 'shifts', 'people',
                     'commitment', 'recruitment'):
            action = self.env.ref('retail_attendance_analytics.action_analytics_%s' % page)
            with self.subTest(page=page):
                self.browser_js('/odoo/action-%s' % action.id, RENDERED, login='admin')
