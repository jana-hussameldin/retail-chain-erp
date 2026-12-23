from odoo.tests import HttpCase, tagged

# Polls rather than waiting a fixed time: the board is ready when its cards are drawn, and a board
# that never arrives has to fail the test instead of passing on an empty screen.
RENDERED = """
    const started = Date.now();
    (function check() {
        const board = document.querySelector(".rc_dash .rc_kpi:not(.rc_skeleton)");
        const branches = document.querySelectorAll(".rc_dash .rc_rail .rc_rail_item")[1];
        if (board && branches) {
            branches.click();
            setTimeout(() => {
                if (document.querySelector(".rc_branch_grid, .rc_empty")) {
                    console.log("test successful");
                } else {
                    console.error("the branches tab never rendered");
                }
            }, 500);
        } else if (Date.now() - started > 30000) {
            console.error("the follow-up board never finished rendering");
        } else {
            setTimeout(check, 200);
        }
    })();
"""


ZAKI = """
    const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    const $ = (selector) => document.querySelector(selector);
    async function until(what, condition, timeout = 20000) {
        const started = Date.now();
        for (;;) {
            const value = condition();
            if (value) {
                return value;
            }
            if (Date.now() - started > timeout) {
                throw new Error("timed out waiting for " + what);
            }
            await sleep(50);
        }
    }
    (async () => {
        try {
            const card = await until("the board", () => $(".rc_dash .rc_kpi:not(.rc_skeleton)"));
            await until("his greeting", () => $(".rc_zaki_bubble"));
            card.dispatchEvent(new MouseEvent("mouseenter"));
            await until("him thinking", () => $(".rc_zaki_dots") && card.classList.contains("rc_scanning"));
            await until("his reading", () => $(".rc_zaki_text") && !$(".rc_zaki_dots"));
            const label = card.querySelector(".rc_kpi_label").textContent.trim();
            if (!$(".rc_zaki_bubble b").textContent.includes(label)) {
                throw new Error("he read another card than the one under the pointer");
            }
            card.dispatchEvent(new MouseEvent("mouseleave"));
            const ring = $(".rc_ring");
            if (ring) {
                ring.click();
                await until("the ring's parts", () => document.querySelectorAll(".rc_zaki_steps tr").length === 4);
            }
            console.log("test successful");
        } catch (error) {
            console.error(error.message);
        }
    })();
"""

# UX review, present, late, not in, absent and waiting were on the ring and again as the "Today"
# cards right below it.
TODAY_ONCE = """
    const started = Date.now();
    const onRing = ["present_today", "late_today", "not_in_today", "absent_today", "pending_today"];
    (function check() {
        const ring = document.querySelector(".rc_dash .rc_ring");
        if (ring && document.querySelector(".rc_dash .rc_kpi:not(.rc_skeleton)")) {
            const twice = onRing.filter((key) => document.querySelector(`.rc_dash .rc_kpi[data-key="${key}"]`));
            if (twice.length) {
                console.error("on the ring and again as a card: " + twice.join(", "));
            } else {
                console.log("test successful");
            }
        } else if (Date.now() - started > 30000) {
            console.error("the ring never rendered");
        } else {
            setTimeout(check, 200);
        }
    })();
"""


@tagged('post_install', '-at_install')
class TestDashboardPage(HttpCase):
    """The follow-up board and its Branches tab open in a real browser without a JavaScript
    error: the Python tests prove the figures, not a template that fails to render them."""

    def test_the_board_renders_in_the_browser(self):
        action = self.env.ref('retail_dashboard.action_retail_dashboard')
        self.browser_js('/odoo/action-%s' % action.id, RENDERED, login='admin')

    def test_zaki_reads_the_card_the_pointer_rests_on_and_takes_the_ring_apart(self):
        """a card the pointer rests on is thought over and read, with an offer
        to open what it counts; a click on the ring shows its parts adding up to it."""
        action = self.env.ref('retail_dashboard.action_retail_dashboard')
        self.browser_js('/odoo/action-%s' % action.id, ZAKI, login='admin')

    def test_today_is_told_once_on_the_ring_not_again_as_cards(self):
        action = self.env.ref('retail_dashboard.action_retail_dashboard')
        self.browser_js('/odoo/action-%s' % action.id, TODAY_ONCE, login='admin')
