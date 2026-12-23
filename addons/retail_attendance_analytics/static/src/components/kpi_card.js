import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { formatFigure } from "../format";

export class AnalyticsKpiCard extends Component {
    static template = "retail_attendance_analytics.KpiCard";
    static props = {
        card: Object,
        currencyId: { type: [Number, Boolean], optional: true },
        onOpen: Function,
    };

    /** A dash, not a zero, for a card with nothing to measure yet: 0% reads as a verdict. */
    get value() {
        const { value, unit } = this.props.card;
        if (value === null || value === undefined) {
            return "—";
        }
        return formatFigure(value, unit, this.props.currencyId);
    }

    get previous() {
        const card = this.props.card;
        if (card.no_compare) {
            return _t("No comparison yet: the rule began after the previous period started");
        }
        if (card.previous === null || card.previous === undefined) {
            return "";
        }
        return _t("Previous period: %(value)s", {
            value: formatFigure(card.previous, card.unit, this.props.currencyId),
        });
    }

    /**
     * Green or red by what the change means, not by which way it points. More late days is bad
     * news; more approved overtime hours is not. A neutral figure gets no colour at all.
     */
    get trendClass() {
        const { delta, tone } = this.props.card;
        if (!delta) {
            return "ga_trend_flat";
        }
        if (tone === "neutral") {
            return "ga_trend_neutral";
        }
        const risingIsGood = tone === "positive";
        return delta > 0 === risingIsGood ? "ga_trend_good" : "ga_trend_bad";
    }

    get deltaText() {
        const delta = this.props.card.delta;
        // Isolated left to right: in an Arabic line "+12%" otherwise reads "12%+".
        return `⁦${delta > 0 ? "+" : ""}${delta}%⁩`;
    }
}
