import { onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";
import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";

// The review lists (families, items of one name, competitor links) open on every row: the chips
// over the list say how many wait, were approved or rejected, and show only those. A chip is the
// search view's own filter of that name, so the search bar shows it too.
const CHIPS = [
    { state: null, label: _t("All") },
    { state: "pending", label: _t("Waiting for you") },
    { state: "approved", label: _t("Approved") },
    { state: "rejected", label: _t("Rejected") },
];

// The competitor links list looks an item of ours up against every competitor.
const LINKS = "retail.sales.market.link";
const LOOKUP_MS = 350;

export class ReviewListController extends ListController {
    static template = "retail_smart_sales.ReviewList";

    setup() {
        super.setup();
        this.reviewOrm = useService("orm");
        this.chips = useState({ counts: {}, cards: [] });
        this.lookup = useState({ term: "", items: null, busy: false });
        onWillStart(() => this.loadCounts());
        // A decision moves a row from one chip to another; a burst of updates is read once.
        useBus(this.model.bus, "update", () => {
            clearTimeout(this.countsTimer);
            this.countsTimer = setTimeout(() => this.loadCounts(), 400);
        });
        onWillUnmount(() => {
            clearTimeout(this.countsTimer);
            clearTimeout(this.lookupTimer);
        });
    }

    get looksUp() {
        return this.props.resModel === LINKS;
    }

    onLookup(term) {
        this.lookup.term = term;
        clearTimeout(this.lookupTimer);
        this.lookupTimer = setTimeout(() => this.runLookup(), LOOKUP_MS);
    }

    async runLookup() {
        const term = this.lookup.term.trim();
        if (term.length < 2) {
            this.lookup.items = null;
            return;
        }
        this.lookup.busy = true;
        try {
            const { items } = await this.reviewOrm.call(LINKS, "search_product", [term]);
            if (term === this.lookup.term.trim()) {
                this.lookup.items = items;
            }
        } finally {
            this.lookup.busy = false;
        }
    }

    clearLookup() {
        this.lookup.term = "";
        this.lookup.items = null;
    }

    /** «اربط», «مش هو» or «فك الربط» on what one competitor has for our item; then the list again. */
    async decide(item, rival, approve) {
        if (rival.state === "candidate") {
            await this.reviewOrm.call(LINKS, "link_offer", [rival.competitor, rival.key, item.item_id, item.unit_id, approve]);
        } else if (rival.link_id) {
            await this.reviewOrm.call(LINKS, approve ? "action_approve" : "action_reject", [[rival.link_id]]);
        }
        await Promise.all([this.runLookup(), this.model.load()]);
    }

    async loadCounts() {
        const { counts, cards } = await this.reviewOrm.call(this.props.resModel, "review_counts", []);
        Object.assign(this.chips, { counts, cards });
    }

    get chipList() {
        const counts = this.chips.counts;
        const all = Object.values(counts).reduce((sum, n) => sum + n, 0);
        return CHIPS.map((chip) => ({ ...chip, count: chip.state ? counts[chip.state] || 0 : all }));
    }

    stateFilters() {
        return this.env.searchModel.getSearchItems(
            (item) => item.type === "filter" && ["pending", "approved", "rejected"].includes(item.name)
        );
    }

    isChipOn(chip) {
        const active = this.stateFilters().filter((item) => item.isActive);
        return chip.state ? active.length === 1 && active[0].name === chip.state : !active.length;
    }

    onChip(chip) {
        const filters = this.stateFilters();
        const searchModel = this.env.searchModel;
        for (const groupId of new Set(filters.filter((item) => item.isActive).map((item) => item.groupId))) {
            searchModel.deactivateGroup(groupId);
        }
        const wanted = chip.state && filters.find((item) => item.name === chip.state);
        if (wanted) {
            searchModel.toggleSearchItem(wanted.id);
        }
    }
}

registry.category("views").add("gss_review_list", { ...listView, Controller: ReviewListController });
