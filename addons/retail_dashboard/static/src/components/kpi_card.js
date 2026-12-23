import { Component, onWillUpdateProps, useState } from "@odoo/owl";

// Long enough to read as movement, short enough that nobody waits for it. Anything past about a
// second and the number stops being information and starts being an animation.
const COUNT_UP_MS = 650;

export class KpiCard extends Component {
    static template = "retail_dashboard.KpiCard";
    static props = {
        card: Object,
        onOpen: { type: Function, optional: true },
        // Zaki reads the card the pointer rests on, and sweeps it while he thinks.
        onRest: { type: Function, optional: true },
        onLeave: { type: Function, optional: true },
        scanning: { type: Boolean, optional: true },
    };

    setup() {
        this.state = useState({ shown: 0 });
        this.countUp(this.props.card.value);
        onWillUpdateProps((next) => {
            if (next.card.value !== this.props.card.value) {
                this.countUp(next.card.value);
            }
        });
    }

    /**
     * Walk the displayed figure up to the real one.
     *
     * Driven by requestAnimationFrame rather than a fixed interval so it follows the screen
     * instead of fighting it, and it lands on the exact value rather than the last step before
     * it -- a card that counts to 100 and stops at 98 is worse than one that does not move.
     */
    countUp(target) {
        const from = this.state.shown;
        const started = performance.now();
        const step = (now) => {
            const progress = Math.min((now - started) / COUNT_UP_MS, 1);
            // Ease out: fast at first, settling at the end.
            const eased = 1 - Math.pow(1 - progress, 3);
            this.state.shown = from + (target - from) * eased;
            if (progress < 1) {
                requestAnimationFrame(step);
            } else {
                this.state.shown = target;
            }
        };
        requestAnimationFrame(step);
    }

    // One object: OWL reads an array of classes by its indices, so ['rc_kpi_alert', 'rc_scanning']
    // gave the card the classes "0" and "1" and neither its tone nor the sweep.
    get cardClass() {
        return {
            ["rc_kpi_" + this.props.card.tone]: true,
            rc_scanning: Boolean(this.props.scanning),
        };
    }

    get display() {
        const value = this.state.shown;
        if (this.props.card.unit === "days") {
            return (Math.round(value * 100) / 100).toLocaleString(undefined, {
                maximumFractionDigits: 2,
            });
        }
        if (this.props.card.unit === "percent") {
            return (Math.round(value * 10) / 10).toLocaleString(undefined, {
                maximumFractionDigits: 1,
            });
        }
        if (this.props.card.unit === "money") {
            return value.toLocaleString(undefined, {
                minimumFractionDigits: 0,
                maximumFractionDigits: 0,
            });
        }
        return Math.round(value).toLocaleString();
    }

    /**
     * Which way the arrow points, and whether that is good news.
     *
     * The direction of a number is not the same as its meaning: more late arrivals is a rise and
     * a problem, more people present is a rise and not. The model says which tone a card carries
     * and the arrow is read against it, so nothing here is coloured green merely for going up.
     */
    get trend() {
        const delta = this.props.card.delta;
        if (delta === null || delta === undefined) {
            return null;
        }
        const rising = delta > 0;
        const badWhenRising = ["warning", "alert"].includes(this.props.card.tone);
        return {
            rising,
            flat: delta === 0,
            // Isolated left to right: in an Arabic line "+12%" otherwise reads "12%+".
            label: `⁦${delta > 0 ? "+" : ""}${delta}%⁩`,
            good: delta === 0 ? null : rising !== badWhenRising,
        };
    }

    rest() {
        if (this.props.onRest) {
            this.props.onRest(this.props.card, this.trend);
        }
    }

    leave() {
        if (this.props.onLeave) {
            this.props.onLeave(this.props.card);
        }
    }

    open() {
        if (this.props.onOpen) {
            this.props.onOpen(this.props.card);
        }
    }
}
