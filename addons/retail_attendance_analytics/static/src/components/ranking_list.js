import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { formatFigure } from "../format";

/** A top-N list, each bar scaled to the largest value shown and each row opening its records. */
export class AnalyticsRankingList extends Component {
    static template = "retail_attendance_analytics.RankingList";
    static props = {
        block: Object,
        currencyId: { type: [Number, Boolean], optional: true },
        onOpen: Function,
    };

    get max() {
        return Math.max(1, ...this.props.block.items.map((item) => item.value || 0));
    }

    width(item) {
        return `${Math.max(2, Math.round(((item.value || 0) / this.max) * 100))}%`;
    }

    format(item) {
        return formatFigure(item.value, this.props.block.unit, this.props.currencyId);
    }

    open(item) {
        const { block } = this.props;
        this.props.onOpen(block.model, item.domain, `${block.title} - ${item.name}`);
    }

    get emptyText() {
        return this.props.block.empty || _t("Nothing to show for this period.");
    }
}
