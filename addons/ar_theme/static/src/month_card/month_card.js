/** @odoo-module **/
// The month on screen, one look everywhere: the step back, the month by name with its 21st-to-20th
// span under it, the step forward, and a way back to this month and to all months where the screen
// has them. The lists (quick bar) and the client screens use this component; the forms build the
// same markup with the same classes (month_card.scss).
import { Component, useState } from "@odoo/owl";

export class RetailMonthCard extends Component {
    static template = "ar_theme.MonthCard";
    static props = {
        name: String,
        period: { type: String, optional: true },
        current: { type: Boolean, optional: true },
        onStep: Function,
        onCurrent: { type: Function, optional: true },
        onAll: { type: Function, optional: true },
        allActive: { type: Boolean, optional: true },
        // A range of the reader's own: given, the card offers «فترة مخصصة» and calls onCustom(from,
        // to) with ISO dates; custom says one is on screen, with customFrom / customTo.
        onCustom: { type: Function, optional: true },
        custom: { type: Boolean, optional: true },
        customFrom: { type: String, optional: true },
        customTo: { type: String, optional: true },
        // Opened from the start: a screen whose own «custom» button brought the card up.
        customOpen: { type: Boolean, optional: true },
    };

    setup() {
        this.state = useState({ open: !!this.props.customOpen, from: this.props.customFrom || "",
                                to: this.props.customTo || "" });
    }

    toggleCustom() {
        this.state.open = !this.state.open;
        if (this.state.open) {
            this.state.from = this.props.customFrom || "";
            this.state.to = this.props.customTo || "";
        }
    }

    get canApply() {
        return this.state.from && this.state.to && this.state.from <= this.state.to;
    }

    applyCustom() {
        if (this.canApply) {
            this.props.onCustom(this.state.from, this.state.to);
            this.state.open = false;
        }
    }
}
