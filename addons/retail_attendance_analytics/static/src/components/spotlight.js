import { Component } from "@odoo/owl";
import { formatFigure } from "../format";

/**
 * The one person a ranking puts first, set apart from the lists: the owner rewards them, so their
 * name, branch and days have to read at a glance. The whole card opens the days behind the share.
 */
export class AnalyticsSpotlight extends Component {
    static template = "retail_attendance_analytics.Spotlight";
    static props = {
        block: Object,
        onOpen: Function,
    };

    get value() {
        return formatFigure(this.props.block.person.value, "percent");
    }

    open() {
        const { block } = this.props;
        this.props.onOpen(block.model, block.person.domain, `${block.title} - ${block.person.name}`);
    }
}
