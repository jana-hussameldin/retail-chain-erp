"""The screen in a real browser, against the made-up chain of tests/common.py: what a click opens,
what the period bar says on a page that does not read the period, and the send button.

The Python tests prove the figures. Only a browser sees a card that asks the server for a drill named
"amount", a double click that stacks the same level twice, or a send that says "sent" when nobody got
it. Every scenario also records, on the server, the drills and sends the screen really asked for.
"""
import json
import time
from contextlib import contextmanager
from unittest.mock import patch

from odoo import api
from odoo.tests import HttpCase, tagged

from .common import SalesMirrorCase

DRILLS = 'odoo.addons.retail_smart_sales.models.drills.sales'

# Shared by every scenario. It waits for what it needs rather than a fixed time, and names what it
# waited for when that never came. The page has answered once it is drawn and the refresh icon has
# stopped turning: both exist before and after the fixes, so an old screen fails on the defect itself.
PRELUDE = """
    const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    const $ = (selector) => document.querySelector(selector);
    const $$ = (selector) => [...document.querySelectorAll(selector)];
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
    function check(what, ok) {
        if (!ok) {
            throw new Error(what);
        }
    }
    const settled = () => until("the page", () => $(".gss_grid") && !$(".gss_toolbar .fa-refresh.fa-spin"));
    const crumbs = () => $$(".gss_crumbs button").length;
    const scope = () => $(".gss_scope") && $(".gss_scope").textContent.trim();
"""


@tagged('post_install', '-at_install')
class TestG6Screen(SalesMirrorCase, HttpCase):

    def _run(self, page, steps, **values):
        """Opens `page` as the administrator and runs `steps`, with `values` as V."""
        action = self.env.ref('retail_smart_sales.action_smart_sales_%s' % page)
        code = """(async () => {
            %s
            const V = %s;
            try {
                await settled();
                %s
                console.log("test successful");
            } catch (error) {
                console.error(error.message);
            }
        })();""" % (PRELUDE, json.dumps(values), steps)
        self.browser_js('/odoo/action-%s' % action.id, code, login='admin', timeout=90)

    def _admin_page(self, page, **filters):
        """The page as the browser gets it: the administrator's language decides every sentence."""
        lang = self.env.ref('base.user_admin').lang
        Smart = self.env['retail.smart.sales'].with_context(lang=lang)
        return Smart.get_page(page, {'period': 'month', **filters})

    @contextmanager
    def _drills(self):
        """The kinds of drill the screen asks the server for, in order."""
        Model = type(self.env['retail.smart.sales'])
        drill = Model.drill
        kinds = []

        @api.model
        def recorded(model, kind, params, offset=0):
            kinds.append(kind)
            return drill(model, kind, params, offset)

        with patch.object(Model, 'drill', recorded):
            yield kinds

    # ------------------------------------------------------------------ the sales data down

    def test_when_the_sales_data_stops_answering_the_figures_stay_under_a_card(self):
        """The stock page's first
        read answers; reading it again finds the sales data down."""
        from ..models.core.db import SalesDataUnreachable
        Model = type(self.env['retail.smart.sales'])
        get_page = Model.get_page
        calls = []

        @api.model
        def down_after_one(model, page, filters=None, part=None):
            calls.append(page)
            if page == 'stock' and calls.count('stock') > 1:
                raise SalesDataUnreachable("down")
            return get_page(model, page, filters, part)

        self.env['ir.config_parameter'].sudo().search([('key', '=', 'retail_smart_sales.unreachable_told')]).unlink()
        with patch.object(Model, 'get_page', down_after_one):
            self._run('stock', """
                $(".gss_toolbar .fa-refresh").closest("button").click();
                const card = await until("the card", () => $(".gss_unreachable"));
                check("the figures read before are still there", $(".gss_grid"));
                check("no error dialog", !$(".o_error_dialog"));
                check("no server words", !$(".gss_error"));
                check("it says when the figures were read", card.querySelector("bdi"));
                card.querySelector(".btn-secondary").click();
                await until("the administrators told", () => $(".gss_unreachable_told"));
            """)
        self.assertGreaterEqual(calls.count('stock'), 2)
        self.assertTrue(self.env['ir.config_parameter'].sudo().get_param('retail_smart_sales.unreachable_told'))

    # ------------------------------------------------------------------ what a click opens

    def test_a_card_with_nothing_to_open_opens_nothing(self):
        """R34: a card's `kind` is its number format. The stock page's days of sales has neither a
        drill nor a page: it used to ask for a drill named "int" and show an error."""
        cover = next(k for k in self.page('stock')['kpis'] if k['key'] == 'cover')
        self.assertFalse(cover['drill'] or cover['page'])
        with self._drills() as kinds:
            self._run('stock', """
                const inert = $$(".gss_kpi:not(.gss_click)");
                check("the stock page has a card with nothing to open", inert.length);
                inert.forEach((card) => card.click());
                await sleep(800);
                check("no error dialog", !$(".o_error_dialog"));
                check("no drill opened", !$(".gss_drill_backdrop"));
                for (const card of inert) {
                    check("a card with nothing to open does not look clickable",
                          getComputedStyle(card).cursor === "default");
                }
            """)
        self.assertEqual(kinds, [])

    def test_a_figure_worked_out_from_others_opens_nothing(self):
        """R22: the forecast is expected, not sold, so its cell carries a null drill. It used to open
        the row's list of days sold, which never added up to it; the cell beside it still opens."""
        page = self.page('forecast')
        at = next(i for i, s in enumerate(page['sections']) if s['key'] == 'branches')
        table = page['sections'][at]
        keys = [c[0] for c in table['columns']]
        row = next(i for i, r in enumerate(table['rows'])
                   if r['drill'] and 'forecast' in r['drills'] and r['drills']['forecast'] is None)
        with self._drills() as kinds:
            self._run('forecast', """
                const cells = $$(".gss_grid > .gss_card")[V.at].querySelectorAll("tbody tr")[V.row].children;
                cells[V.forecast].click();
                await sleep(800);
                check("the forecast opens nothing", !$(".gss_drill_backdrop"));
                cells[V.last_month].click();
                await until("last month's days", () => $(".gss_drill_backdrop"));
                check("last month opens its days", crumbs() === 1);
            """, at=at, row=row, forecast=keys.index('forecast'), last_month=keys.index('last_month'))
        self.assertEqual(kinds, ['branch_days'])

    def test_a_drill_opens_once_and_a_late_answer_is_dropped(self):
        """R54: a double click stacked the same level twice, a second row clicked before the first
        answered went under it as its child, and an answer arriving after the drill was closed opened
        it again."""
        keys = [k['key'] for k in self.page('owner')['kpis']]
        with self._drills() as kinds:
            self._run('owner', """
                const net = $$(".gss_kpi")[V.net];
                net.click();
                net.click();
                await until("the branches", () => $(".gss_drill_backdrop"));
                await sleep(800);
                check("a double click opens one level", crumbs() === 1);
                const rows = $$(".gss_drill_body tbody tr.gss_click");
                check("the branches drill lists two branches", rows.length >= 2);
                rows[0].firstElementChild.click();
                rows[1].firstElementChild.click();
                await until("the first branch's days", () => crumbs() === 2);
                await sleep(800);
                check("a second branch is not put under the first", crumbs() === 2);
                $$(".gss_crumbs button")[0].click();
                await until("back to the branches", () => crumbs() === 1);
                $(".gss_drill_body tbody tr.gss_click td").click();
                $(".gss_drill_close").click();
                await sleep(800);
                check("an answer after the drill was closed does not open it again", !$(".gss_drill_backdrop"));
            """, net=keys.index('net'))
        # A branch's name opens the branch at a glance, its figures their days.
        self.assertEqual(kinds, ['branches', 'branch', 'branch'])

    def test_zaki_takes_a_money_card_apart_and_the_drill_has_its_tools(self):
        """on a money card shows its steps in Zaki's bubble, each opening its
        rows; the period buttons say whether today and yesterday are complete; a drill compares
        with last month, prints and goes to Excel.

        His greeting, 800 ms after the screen opens, took the bubble whatever it held: a «ليه» clicked
        just before it lost its steps to his hello. The test met it whenever the page answered in 0.6
        to 0.7 s, as on a busy CI machine twice on the evening of; the hour played no part.
        The administrator's page is kept first, as the warm-up keeps it, so the screen draws it at
        once and the click comes before the greeting."""
        admin = self.env.ref('base.user_admin')
        page = self.env['retail.smart.sales'].with_user(admin).with_context(lang=admin.lang).get_page(
            'owner', {'period': 'month'})
        net = self.kpi(page, 'net')
        with self._drills() as kinds:
            self._run('owner', """
                check("today and yesterday say whether they are complete", $$(".gss_day_chip").length === 2);
                check("yesterday is complete", $$(".gss_day_chip")[1].classList.contains("gss_day_whole"));
                const why = await until("the why button", () => $(".gss_why_btn"));
                why.click();
                await until("the steps", () => $$(".gss_zaki_steps tr").length === V.parts);
                await sleep(1500);
                check("his greeting leaves the steps asked for", $$(".gss_zaki_steps tr").length === V.parts);
                $(".gss_zaki_steps tr.gss_click").click();
                await until("the first step's rows", () => $(".gss_drill_backdrop") && crumbs() === 1);
                check("the drill compares with last month", $$(".gss_drill_tools .btn").length >= 3);
                check("the drill has its own close", $(".gss_drill_close"));
                $(".gss_drill_tools .btn").click();
                await until("last month's rows", () => crumbs() === 2);
            """, parts=len(net["steps"]))
        self.assertEqual(kinds[0], net['steps'][0]['drill']['kind'])
        self.assertEqual(kinds[1], kinds[0])

    def test_zaki_reads_only_the_card_the_pointer_rests_on(self):
        """Zaki greets by name and says nothing of his own; a card the pointer
        rests on is thought over, then read with its delta; still resting, he offers its rows."""
        keys = [k['key'] for k in self.page('owner')['kpis']]
        with self._drills() as kinds:
            self._run('owner', """
                await sleep(1500);
                check("he says nothing of his own", !$(".gss_zaki_actions") && !$(".gss_zaki_steps"));
                const card = $$(".gss_kpi")[V.net];
                card.dispatchEvent(new MouseEvent("mouseenter"));
                await until("him thinking", () => $(".gss_zaki_dots") && card.classList.contains("gss_scanning"));
                await until("his reading", () => $(".gss_zaki_text") && !$(".gss_zaki_dots"));
                check("he reads the card he rests on", $(".gss_zaki_bubble b").textContent.includes(V.label));
                const yes = await until("his offer", () => $(".gss_zaki_actions .btn-primary"));
                yes.click();
                await until("the card's rows", () => $(".gss_drill_backdrop") && crumbs() === 1);
            """, net=keys.index('net'), label=self.kpi(self.page('owner'), 'net')['label'])
        self.assertEqual(len(kinds), 1)

    def test_meeting_mode_shows_the_dashboard_as_slides(self):
        """the owner dashboard as slides, one figure each, the arrows and Escape."""
        self._run('owner', """
            const open = await until("the meeting button", () => $(".gss_meeting_btn"));
            open.click();
            await until("the first slide", () => $(".gss_meeting_value"));
            const first = $(".gss_meeting_value").textContent;
            check("the slides have their dots", $$(".gss_meeting_dots i").length >= 3);
            $(".gss_meeting_next").click();
            await until("the next slide", () => $(".gss_meeting_value").textContent !== first);
            document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
            await until("meeting mode closed", () => !$(".gss_meeting"));
        """)

    def test_the_arrows_point_the_way_they_go(self):
        """U12: Odoo turns every fa-angle round under .o_rtl, so the arrows are written left to right
        as Odoo's own pager writes them; the right-to-left ones were turned twice and pointed back."""
        keys = [k['key'] for k in self.page('owner')['kpis']]
        # One invoice a page, so the October invoices need the pager.
        with patch(DRILLS + '.DRILL_PAGE', 1), self._drills() as kinds:
            self._run('owner', """
                $$(".gss_kpi")[V.invoices].click();
                await until("the invoices", () => $(".gss_pager"));
                const [back, next] = $$(".gss_pager button");
                check("back points back", back.querySelector(".fa-angle-left") && back.disabled);
                check("next points on", next.querySelector(".fa-angle-right") && !next.disabled);
                next.click();
                await until("the second page", () => $(".gss_pager span").textContent.trim().startsWith("2-2"));
                check("a page replaces the level, it does not add one", crumbs() === 1);
                $(".gss_drill_body tbody tr.gss_click td").click();
                await until("the invoice", () => crumbs() === 2);
                check("the crumb arrow points from a level to the next",
                      $(".gss_crumbs i").classList.contains("fa-angle-right"));
            """, invoices=keys.index('invoices'))
        self.assertEqual(kinds[:2], ['invoices', 'invoices'])

    # ------------------------------------------------------------------ the days a page reads

    def test_a_page_names_the_days_it_reads_and_hides_the_period_it_ignores(self):
        """C2/R35: the stock page reads the newest backup whatever period is chosen, so its period
        chips claimed days it never read. Every page now names its window (scope_note), a period page
        says when its last day is not over, and a page that ignores the period shows no period."""
        owner = self._admin_page('owner')
        stock = next(i for i, k in enumerate(owner['kpis']) if k['page'] == 'stock')
        self._run('owner', """
            check("the owner page names its days", scope() === V.month);
            check("the owner page reads the period", $(".gss_segmented"));
            check("a whole month is not flagged", !$(".gss_scope.gss_partial"));
            $$(".gss_segmented button")[0].click();
            await until("today", () => scope() === V.today);
            check("a day still being sold says so", $(".gss_scope.gss_partial"));
            $$(".gss_segmented button")[5].click();
            await until("the custom dates", () => $(".gss_dates"));
            await settled();
            $$(".gss_kpi")[V.stock].click();
            await until("the stock page", () => scope() === V.stock_note);
            await settled();
            check("the stock page shows no period", !$(".gss_segmented") && !$(".gss_dates"));
            check("the backup's day is not a day still being sold", !$(".gss_scope.gss_partial"));
        """, month=owner['scope_note'], today=self._admin_page('owner', period='today')['scope_note'],
            stock=stock, stock_note=self._admin_page('stock')['scope_note'])

    def test_old_figures_are_dimmed_while_new_ones_load(self):
        """R53: a new period lit its chip at once while the old figures stayed on screen, as
        clickable as before, until the page came back (seconds for the advisor, which runs twenty)."""
        Model = type(self.env['retail.smart.sales'])
        get_page = Model.get_page

        @api.model
        def slow(model, page, filters=None):
            if (filters or {}).get('period') == 'yesterday':
                time.sleep(1.5)
            return get_page(model, page, filters)

        with patch.object(Model, 'get_page', slow):
            self._run('owner', """
                $$(".gss_segmented button")[1].click();
                const body = await until("the old figures dimmed", () => $(".gss_body.gss_busy"), 1200);
                check("the old figures take no click", getComputedStyle(body).pointerEvents === "none");
                await until("yesterday", () => !$(".gss_body.gss_busy") && !$(".gss_toolbar .fa-refresh.fa-spin"));
                check("the new figures take clicks", getComputedStyle($(".gss_body")).pointerEvents !== "none");
            """)

    # ------------------------------------------------------------------ the cards themselves

    def test_a_card_explains_itself_on_a_tap(self):
        """U14: how a figure is worked out was a tooltip only, which a phone never shows. The icon now
        opens it under the figure without opening the card. U13: the growth badge and the line after
        it ran together ("+27.3%+2.3%")."""
        hint = next(k['hint'] for k in self._admin_page('owner')['kpis'] if (k['drill'] or k['page']) and k['hint'])
        with self._drills() as kinds:
            self._run('owner', """
                const delta = $(".gss_kpi .gss_delta");
                check("a card with a growth", delta);
                check("the growth keeps a space from the line after it",
                      parseFloat(getComputedStyle(delta).getPropertyValue("margin-inline-end")) > 0);
                $(".gss_kpi.gss_click .gss_hint").click();
                await until("the hint under the figure", () => $(".gss_kpi_hint"));
                check("the hint is the card's own", $(".gss_kpi_hint").textContent.trim() === V.hint);
                await sleep(600);
                check("reading the hint does not open the card", !$(".gss_drill_backdrop"));
            """, hint=hint)
        self.assertEqual(kinds, [])

    # ------------------------------------------------------------------ send now

    def test_send_now_asks_first_runs_once_and_says_who_got_it(self):
        """C11, R55, R61: the button sent at once, said "sent to every administrator" whatever came
        back, and sent again on a second click. It now asks, ignores a click while it runs and reports
        the count it gets back: some, nobody, all, or a bare true from a Reports app without the
        count."""
        Model = type(self.env['retail.smart.sales'])
        answers = [{'sent': 1, 'recipients': 2}, {'sent': 0, 'recipients': 2}, {'sent': 2, 'recipients': 2}, True]
        sends = []

        @api.model
        def send(model):
            sends.append(model.env.uid)
            time.sleep(0.5)
            return answers[len(sends) - 1]

        printing = {'action': 'retail_smart_sales.action_smart_sales_owner',
                    'model': 'retail.smart.sales', 'send_method': 'g6_test_send'}
        with patch.object(Model, '_printing_options', lambda model: printing), \
                patch.object(Model, 'g6_test_send', send, create=True):
            self._run('owner', """
                const button = () => $(".gss_print button:last-child");
                // The count, whatever language the sentence around it is in.
                async function sendNow(tone, ...numbers) {
                    $$(".o_notification_close").forEach((close) => close.click());
                    button().click();
                    (await until("the question first", () => $(".modal-footer .btn-primary"))).click();
                    button().click();
                    await sleep(200);
                    check("a second click while it sends asks nothing", !$(".modal-footer"));
                    check("the button is off while it sends", button().disabled);
                    const bar = await until("the " + tone + " notice", () => $(".o_notification_bar.bg-" + tone));
                    const text = bar.closest(".o_notification").textContent;
                    const found = (text.match(/\\d+/g) || []).map(Number);
                    check("the notice gives " + numbers, numbers.every((n) => found.includes(n)));
                    await until("the button back", () => !button().disabled);
                }
                button().click();
                (await until("the question first", () => $(".modal-footer .btn-secondary"))).click();
                await sleep(300);
                await sendNow("warning", 1, 2);
                await sendNow("danger");
                await sendNow("success");
                await sendNow("success");
            """)
        self.assertEqual(len(sends), 4, "a cancelled question sends nothing and every send runs once")

    # ------------------------------------------------------------------ the drawings (features/charts.py)

    def test_the_drawings_open_what_their_figures_count(self):
        """The day's pulse, the branches' race and their league are drawn, and each opens its rows:
        an hour its invoices, a card its days, a card's line its last 30 days."""
        with self._drills() as kinds:
            self._run('owner', """
                const open = async (what, el, expected) => {
                    el.dispatchEvent(new MouseEvent("click", { bubbles: true }));
                    await until(what, () => $(".gss_drill_body tbody tr"));
                    check(what + " opens one level", crumbs() === 1);
                    $(".gss_drill_close").click();
                    await until("the drill closed", () => !$(".gss_drill_backdrop"));
                };
                check("the pulse has its line", $(".gss_curve_line").getAttribute("d").startsWith("M"));
                await open("an hour of the pulse", $(".gss_curve_col.gss_click"));
                await open("a branch of the race", $(".gss_hbar.gss_click"));
                await open("a card of the league", $(".gss_team"));
                await open("a card's line", $(".gss_team .gss_spark"));
            """)
        self.assertEqual(kinds, ['invoices', 'invoices', 'branch_days', 'branch_days'])

    def test_a_date_in_a_table_reads_as_a_day_not_iso(self):
        """, never 22:56: every cell of the stagnant
        page's tables, with the year only when it is not this one."""
        self._run('stagnant', """
            const cells = $$(".gss_table td").map((td) => td.textContent.trim());
            check("no table cell reads as an ISO date", !cells.some((t) => /^\\d{4}-\\d{2}-\\d{2}/.test(t)));
            check("the last sale is there as a day", cells.some((t) => /^\\d{1,2} \\S+( \\d{4})?$/.test(t)));
        """)

    # ------------------------------------------------------------------ the dark theme

    def test_titles_and_buttons_read_in_the_dark(self):
        """The dark bundle keeps Bootstrap's near-black heading colour and its white .btn-light: the
        page title and every section title were black on black, and the send and refresh buttons
        white blocks with white text."""
        printing = {'action': 'retail_smart_sales.action_smart_sales_owner',
                    'model': 'retail.smart.sales', 'send_method': 'get_options'}
        with patch.object(type(self.env['ir.http']), 'color_scheme', lambda model: 'dark'), \
                patch.object(type(self.env['retail.smart.sales']), '_printing_options', lambda model: printing):
            self._run('owner', """
                const rgb = (color) => color.match(/[\\d.]+/g).map(Number);
                const opaque = (el) => {
                    for (; el; el = el.parentElement) {
                        const [r, g, b, a] = rgb(getComputedStyle(el).backgroundColor);
                        if (a === undefined || a > 0.5) {
                            return [r, g, b];
                        }
                    }
                    return [255, 255, 255];
                };
                const luminance = ([r, g, b]) => [r, g, b]
                    .map((v) => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
                    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
                const contrast = (el) => {
                    const [a, b] = [luminance(rgb(getComputedStyle(el).color)), luminance(opaque(el))];
                    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
                };
                check("the page is dark", luminance(opaque($(".gss_scroll"))) < 0.1);
                const read = [
                    ["the page title", $(".gss_band h1")],
                    ["a section title", $(".gss_card h3")],
                    ["send now", $(".gss_print button:last-child")],
                    ["refresh", $(".gss_toolbar .fa-refresh").closest("button")],
                ];
                for (const [what, el] of read) {
                    const ratio = contrast(el);
                    check(what + " reads in the dark (contrast " + ratio.toFixed(2) + ")", ratio >= 4.5);
                }
            """)
