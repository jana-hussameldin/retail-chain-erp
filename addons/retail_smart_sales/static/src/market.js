import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { SmartSales } from "./smart_sales";

// «أسعار المنافسين»: the links to our items as a tab of the page, an item card that opens on its
// sales, and Zaki reading every card the pointer rests on, his words typed out.

const LINKS = "retail.sales.market.link";
const SEARCH_MS = 400;

patch(SmartSales.prototype, {
    setup() {
        super.setup(...arguments);
        Object.assign(this.state, {
            cardOpen: {},
            links: { state: "pending", term: "", rows: [], total: 0, offset: 0, page: 40, counts: {},
                     confident: 0, busy: false, loaded: false, lookup: null },
        });
    },

    setTab(tab) {
        super.setTab(tab);
        if (tab === "links" && !this.state.links.loaded) {
            this.loadLinks();
        }
    },

    async load() {
        await super.load(...arguments);
        if (this.state.tab === "links") {
            this.loadLinks();
        }
    },

    // ------------------------------------------------------------------ the page's choices

    marketSearchSoon(term) {
        clearTimeout(this.marketSearchTimer);
        this.marketSearchTimer = setTimeout(() => this.setMarketFilter("market_search", term.trim()), SEARCH_MS);
    },

    get marketCallout() {
        const waiting = this.state.data && this.state.data.market_waiting;
        if (!waiting || !waiting.pending) {
            return null;
        }
        return {
            title: _t("The comparison is thin while %(count)s links wait for you.", { count: waiting.pending }),
            text: waiting.confident
                ? _t("Start with the %(count)s close enough to approve at one click: one brand, one size.",
                     { count: waiting.confident })
                : _t("Approve each one that is the same product in the same pack."),
        };
    },

    tabBadge(tab) {
        const badges = this.state.data && this.state.data.tab_badges;
        return badges && badges[tab.id] ? badges[tab.id] : null;
    },

    // ------------------------------------------------------------------ the cards

    /** The chip a table opens on: the owner's own pick, else the section's (where we are dearer). */
    rowFilterOf(section) {
        return section.key in this.state.rowFilter ? this.state.rowFilter[section.key] : section.filter_default || null;
    },

    cardKey(section, row) {
        return `${section.key}:${row.item_id || ""}:${row.unit_id || ""}:${row.competitor_id || row.competitor || ""}`;
    },

    cardClass(section, row) {
        return { ...this.rowClass(row), gss_click: true, gss_scanning: this.state.zaki.scan === this.cardKey(section, row),
                 gss_rcard_open: this.isCardOpen(section, row) };
    },

    isCardOpen(section, row) {
        return Boolean(this.state.cardOpen[this.cardKey(section, row)]);
    },

    /** A card with more under it (an item's sales) opens there; any other opens its rows. */
    clickCard(section, row) {
        if (section.cards.more) {
            const key = this.cardKey(section, row);
            this.state.cardOpen[key] = !this.state.cardOpen[key];
        } else {
            this.openDrill(row.drill);
        }
    },

    rivalShare(rival, which) {
        const all = rival.cheaper + rival.dearer + rival.same;
        return `width: ${all ? Math.round((rival[which] / all) * 100) : 0}%`;
    },

    // ------------------------------------------------------------------ Zaki on every card

    /** The pointer resting on a card of the page: Zaki reads it, as he reads a figure. */
    zakiOnCard(section, row) {
        if (!row.zaki) {
            return;
        }
        this.zakiRest({ key: this.cardKey(section, row), label: row.item || row.name || row.our_name, hint: row.zaki,
                        tone: row.tone, drill: row.drill, ai: true });
    },

    zakiOffCard(section, row) {
        const resting = this.zakiRead.resting;
        if (resting && resting.key === this.cardKey(section, row)) {
            this.zakiLeave(resting);
        }
    },

    zakiOnLink(link) {
        this.zakiRest({ key: `link:${link.id}`, label: link.our_name, hint: link.zaki, ai: true,
                        tone: link.other_brand ? "bad" : link.confident ? "good" : null });
    },

    zakiOffLink(link) {
        const resting = this.zakiRead.resting;
        if (resting && resting.key === `link:${link.id}`) {
            this.zakiLeave(resting);
        }
    },

    // ------------------------------------------------------------------ the links tab

    async loadLinks(offset = 0) {
        const links = this.state.links;
        links.busy = true;
        try {
            const result = await this.orm.call(LINKS, "review_rows", [links.state, links.term, offset]);
            Object.assign(links, { rows: result.rows, total: result.total, offset: result.offset, page: result.page,
                                   counts: result.counts, confident: result.confident, loaded: true });
        } finally {
            links.busy = false;
        }
    },

    setLinksState(state) {
        this.state.links.state = state;
        this.loadLinks();
    },

    linksSearchSoon(term) {
        this.state.links.term = term;
        clearTimeout(this.linksTimer);
        this.linksTimer = setTimeout(() => this.lookUpLinks(), SEARCH_MS);
    },

    async lookUpLinks() {
        const term = this.state.links.term.trim();
        await this.loadLinks();
        this.state.links.lookup = term.length >= 2
            ? (await this.orm.call(LINKS, "search_product", [term])).items
            : null;
    },

    /** Approve, reject or send back to waiting; the page's figures change with it. */
    async decideLink(link, method) {
        await this.orm.call(LINKS, method, [[link.id]]);
        await this.afterLinks();
    },

    /** «اربط» or «مش هو» on what the lookup found for one of our items. */
    async decideFound(item, rival, approve) {
        if (rival.state === "candidate") {
            await this.orm.call(LINKS, "link_offer", [rival.competitor, rival.key, item.item_id, item.unit_id, approve]);
        } else if (rival.link_id) {
            await this.orm.call(LINKS, approve ? "action_approve" : "action_reject", [[rival.link_id]]);
        }
        await this.afterLinks();
    },

    async approveConfident() {
        const count = await this.orm.call(LINKS, "approve_confident", []);
        this.notification.add(_t("%(count)s links approved.", { count }), { type: "success" });
        await this.afterLinks();
    },

    async refreshLinks() {
        const action = await this.orm.call(LINKS, "action_refresh_links", [[]]);
        await this.afterLinks();
        if (action && action.params) {
            this.notification.add(action.params.message, { type: action.params.type });
        }
    },

    async afterLinks() {
        await this.lookUpLinks();
        this.load();
    },

    get confidentLabel() {
        return _t("Approve the %(count)s close enough", { count: this.state.links.confident });
    },
});
