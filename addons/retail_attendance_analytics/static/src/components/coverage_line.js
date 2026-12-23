import { Component } from "@odoo/owl";

/**
 * What a ranking rests on, in one line: how many days it counted, how many it could not, and who
 * is ranked. Each figure opens the rows behind it, like every other figure on these pages.
 */
export class AnalyticsCoverageLine extends Component {
    static template = "retail_attendance_analytics.CoverageLine";
    static props = {
        block: Object,
        onOpen: Function,
    };

    open(item) {
        const { block } = this.props;
        this.props.onOpen(block.model, item.domain, `${block.title} - ${item.label}`,
            item.context || {});
    }
}
