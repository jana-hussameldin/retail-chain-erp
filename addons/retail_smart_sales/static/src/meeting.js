import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { SmartSales, money } from "./smart_sales";

// Meeting mode: the owner dashboard as slides. The key handler stays in smart_sales.js, a field
// bound to the instance so it can be removed again.

patch(SmartSales.prototype, {
    // ------------------------------------------------------------------ meeting mode

    /**
     * The owner dashboard as slides for a meeting: one big
     * figure each, its comparison and one line, read from the page's own cards -- nothing worked
     * out again, so a slide says what the dashboard says.
     */
    get meetingSlides() {
        const data = this.state.data;
        if (this.state.page !== "owner" || !data) {
            return [];
        }
        const kpi = (key) => data.kpis.find((k) => k.key === key);
        const money = (k) => (k && k.value !== null && k.value !== undefined ? this.format(k.value, "amount") : null);
        const chip = (k) => (k && k.delta !== null && k.delta !== undefined
            ? { text: _t("%(delta)s %(vs)s", { delta: this.format(k.delta, "delta"), vs: this.vsCompared }),
                up: k.delta >= 0 } : null);
        const slides = [];
        const net = kpi("net");
        if (net) {
            const close = kpi("month_close");
            slides.push({ title: net.label, value: money(net), unit: _t("EGP"), chip: chip(net),
                          line: close ? _t("The month should close at %(value)s EGP.", { value: money(close) }) : "" });
        }
        const profit = kpi("profit");
        if (profit) {
            const margin = kpi("margin");
            slides.push({ title: profit.label, value: money(profit), unit: _t("EGP"), chip: chip(profit),
                          line: margin ? _t("A margin of %(margin)s, before tax.", { margin: this.format(margin.value, "pct") }) : "" });
        }
        const invoices = kpi("invoices");
        if (invoices) {
            const ticket = kpi("ticket");
            slides.push({ title: invoices.label, value: this.format(invoices.value, "int"), unit: "", chip: chip(invoices),
                          line: ticket ? _t("An average invoice of %(value)s EGP.", { value: this.format(ticket.value, "money") }) : "" });
        }
        const league = (data.sections || []).find((s) => s.key === "league");
        if (league && league.rows.length) {
            const first = league.rows[0];
            slides.push({ title: _t("Every branch"), value: first.label, unit: "", small: true,
                          chip: first.growth !== null && first.growth !== undefined
                              ? { text: _t("%(delta)s %(vs)s", { delta: this.format(first.growth, "delta"), vs: this.vsCompared }),
                                  up: first.growth >= 0 } : null,
                          rows: league.rows.slice(0, 5).map((r) => ({ label: r.label, value: this.format(r.value, "amount"), tone: r.tone })) });
        }
        const stock = kpi("stock");
        if (stock) {
            const rate = kpi("discount_rate");
            slides.push({ title: stock.label, value: money(stock), unit: _t("EGP"), chip: null,
                          line: rate ? _t("Discounts: %(rate)s of sales.", { rate: this.format(rate.value, "pct") }) : (stock.sub || "") });
        }
        return slides;
    },

    get meetingSlide() {
        return this.meetingSlides[this.state.meeting] || null;
    },

    openMeeting() {
        this.state.meeting = 0;
        const el = document.documentElement;
        if (el.requestFullscreen && !document.fullscreenElement) {
            el.requestFullscreen().catch(() => {});
        }
    },

    closeMeeting() {
        this.state.meeting = -1;
        if (document.fullscreenElement && document.exitFullscreen) {
            document.exitFullscreen().catch(() => {});
        }
    },

    stepMeeting(delta) {
        const n = this.meetingSlides.length;
        if (n) {
            this.state.meeting = (this.state.meeting + delta + n) % n;
        }
    },
});
