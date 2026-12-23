from odoo.tests import HttpCase, TransactionCase, tagged

# The bar's own code in the browser, on Odoo's own search model and a server that answers when
# told to, so the order of the replies is the test's to choose.
QUICK_BAR = """
    (async () => {
        const started = Date.now();
        const get = (name) => odoo.loader.modules.get(name);
        while (!(get("@ar_theme/quick_list/quick_list") && get("@web/search/search_model"))) {
            if (Date.now() - started > 20000) {
                console.error("the web client never loaded");
                return;
            }
            await new Promise((resolve) => setTimeout(resolve, 200));
        }
        const { RetailQuickBar } = get("@ar_theme/quick_list/quick_list");
        const { SearchModel } = get("@web/search/search_model");
        const fail = (message) => { throw new Error(message); };
        const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

        const pending = [];
        const answer = () => new Promise((resolve) => pending.push(resolve));
        const asked = [];
        const orm = {
            searchCount(model, domain) {
                asked.push({ method: "search_count", domain: JSON.stringify(domain) });
                return answer();
            },
            call(model, method, args, kwargs) {
                asked.push({ method, args, kwargs });
                return answer();
            },
        };
        const search = (query) => {
            const sm = Object.create(SearchModel.prototype);
            Object.assign(sm, {
                resModel: "res.partner", globalDomain: [["active", "=", true]], globalContext: {},
                display: {}, query,
                searchItems: {
                    1: { id: 1, type: "filter", name: "late", description: "Late", groupId: 1,
                         domain: "[('late', '=', True)]" },
                    2: { id: 2, type: "filter", name: "absent", description: "Absent", groupId: 1,
                         domain: "[('absent', '=', True)]" },
                    3: { id: 3, type: "field", fieldName: "employee_id", description: "Employee",
                         groupId: 2 },
                    4: { id: 4, type: "filter", name: "this_month", description: "This month",
                         groupId: 3, domain: "[('date', '>=', '2026-10-21')]" },
                    5: { id: 5, type: "filter", name: "this_month_previous", groupId: 3,
                         description: "Previous month", domain: "[('date', '>=', '2026-09-21')]" },
                },
            });
            return sm;
        };
        const bar = (sm, context) => {
            const b = Object.create(RetailQuickBar.prototype);
            Object.assign(b, { env: { searchModel: sm }, props: { context }, orm,
                               state: { counts: {}, summary: null, summaryName: "" },
                               summaryKey: null });
            return b;
        };
        const employee = (value, label) => (
            { searchItemId: 3, autocompleteValue: { label, value, operator: "=" } });

        // IGT-1: the employee searched for, the month and the action's own domain are in every
        // count; the status shown now is not, since pressing another button swaps it.
        const ali = bar(search([{ searchItemId: 4 }, employee(7, "Ali"), { searchItemId: 2 }]),
                        { retail_quick_filters: ["late", "absent"] });
        const counting = ali.loadCounts();
        const counts = asked.splice(0);
        if (counts.length !== 3) {
            fail(`3 counts were expected (all, late, absent), ${counts.length} were asked`);
        }
        for (const { domain } of counts) {
            for (const part of ['["employee_id","=",7]', '["date",">=","2026-10-21"]',
                                '["active","=",true]']) {
                if (!domain.includes(part)) {
                    fail(`a tile counts beyond the search on screen: ${domain} has no ${part}`);
                }
            }
        }
        if (!counts[1].domain.includes('["late","=",true]') || counts[1].domain.includes('"absent"')) {
            fail(`the Late tile does not count what pressing it shows: ${counts[1].domain}`);
        }
        if (counts[0].domain.includes('"absent"')) {
            fail(`"All" keeps the status on screen: ${counts[0].domain}`);
        }
        pending.splice(0).forEach((resolve) => resolve(2));
        await counting;

        // IGT-2: two searches in a row whose replies come back the other way round -- the counts
        // and the person's month are the later search's.
        const sm = search([{ searchItemId: 4 }]);
        const quick = bar(sm, { retail_quick_filters: ["late"], retail_quick_summary: true });
        const older = quick.loadCounts();
        const olderReplies = pending.splice(0);
        sm.query = [{ searchItemId: 5 }];
        const newer = quick.loadCounts();
        pending.splice(0).forEach((resolve) => resolve(2));
        await newer;
        olderReplies.forEach((resolve) => resolve(300));
        await older;
        if (quick.state.counts.__all !== 2 || quick.state.counts.late !== 2) {
            fail(`an older month's counts replaced the newer: ${JSON.stringify(quick.state.counts)}`);
        }

        asked.splice(0);
        sm.query = [{ searchItemId: 4 }, employee("Ali", "Ali")];
        const first = quick.loadSummary();
        await tick();
        const firstLookup = pending.splice(0);
        sm.query = [{ searchItemId: 4 }, employee("Omar", "Omar")];
        const second = quick.loadSummary();
        await tick();
        pending.splice(0).forEach((resolve) => resolve([[9, "Omar"]]));
        await tick();
        const omarsMonth = pending.splice(0);
        firstLookup.forEach((resolve) => resolve([[7, "Ali"]]));
        await tick();
        pending.splice(0).forEach((resolve) => resolve({ who: "Ali" }));
        omarsMonth.forEach((resolve) => resolve({ who: "Omar" }));
        await Promise.all([first, second]);
        if (quick.state.summaryName !== "Omar" || !quick.state.summary
                || quick.state.summary.who !== "Omar") {
            fail(`the card shows ${quick.state.summaryName}'s month after Omar was searched`);
        }
        console.log("test successful");
    })().catch((error) => console.error(error.message));
"""


@tagged('post_install', '-at_install')
class TestQuickListMonthArrows(TransactionCase):
    """The arrows that step the quick bar through any month are what let the
    month board go: shipped without them, the lists could reach two months and nothing else.
    Read from the compiled bundle, which is what the browser is served."""

    def test_the_month_arrows_are_in_the_bundle(self):
        bundle = self.env['ir.qweb']._get_asset_bundle('web.assets_web', js=True, css=False)
        js = bundle.js().raw.decode()

        self.assertIn('stepMonth', js, "the arrows have no handler")
        self.assertIn('retailMonthOffset', js, "no filter is made for an older month")
        # The arrows are the month card's, one look on every screen.
        self.assertIn('o_rc_mc_step', js, "the arrows are not in the month card's template")
        self.assertIn('RetailMonthCard', js, "the bar does not use the month card")

    def test_a_typed_name_shows_the_persons_month(self):
        """typing a name and pressing Enter showed the name and nothing of the
        month -- only a pick from the list under it did -- and left their days folded away."""
        bundle = self.env['ir.qweb']._get_asset_bundle('web.assets_web', js=True, css=False)
        js = bundle.js().raw.decode()

        self.assertIn('resolveEmployee', js, "a typed name is never matched to the person")
        self.assertIn('groups[0].toggle()', js, "the one person's days stay folded")


@tagged('post_install', '-at_install')
class TestQuickBarCounts(HttpCase):
    """Review. IGT-1: the status tiles counted the whole month while the list showed the
    one employee searched for -- a tile said 300 and pressing it showed 2 rows. IGT-2: replies
    coming back out of order left the month just left under the month on screen."""

    def test_the_tiles_count_the_search_on_screen_and_the_latest_one(self):
        self.browser_js('/odoo', QUICK_BAR, login='admin', timeout=90)
