import { Component, useState } from "@odoo/owl";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { session } from "@web/session";

/**
 * The one «i» in the top bar.
 *
 * For the administrator and HR it opens the handbook in a new tab, as it always has: the
 * instructions are read beside the screen they describe («الاتش ار سيب
 * كتالوج اللي عندهم عادي»). For everybody else it opens a card right under it: his name, his job
 * title, his permissions and the apps that are his («يطلعله اسمه
 * وصلاحياته»), with his full page one click further.
 *
 * Which of the two is decided on the server and sent with the page (models/ir_http.py), so
 * drawing the bar waits on no call. The card's content is asked for on the first opening only,
 * and comes from the same list the full page reads (retail_dashboard/models/
 * welcome_profile.py), so the two never disagree.
 */
export class GuideSystray extends Component {
    static template = "retail_guide.GuideSystray";
    static components = { Dropdown };
    static props = {};

    setup() {
        this.orm = useService("orm");
        this.opensHandbook = Boolean(session.retail_i_opens_handbook);
        this.state = useState({ card: null });
    }

    async loadCard() {
        if (!this.state.card) {
            this.state.card = await this.orm.call("res.users", "retail_profile_card", []);
        }
    }
}

// After the colour-scheme switch (sequence 3), so the bar keeps one order for everybody.
registry
    .category("systray")
    .add("retail_guide.guide", { Component: GuideSystray }, { sequence: 4 });
