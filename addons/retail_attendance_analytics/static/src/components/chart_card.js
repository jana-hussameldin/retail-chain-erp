import { Component, onWillUnmount, useEffect, useRef } from "@odoo/owl";
import { localization } from "@web/core/l10n/localization";
import { _t } from "@web/core/l10n/translation";
import { colorFor, formatDay, formatFigure } from "../format";

/**
 * One Chart.js chart from a block the server built. Every bar, point and slice that carries a
 * domain opens its rows when clicked, so a chart is a way into the records and not only a picture
 * of them.
 */
export class AnalyticsChartCard extends Component {
    static template = "retail_attendance_analytics.ChartCard";
    static props = {
        block: Object,
        currencyId: { type: [Number, Boolean], optional: true },
        onOpen: Function,
    };

    setup() {
        this.canvasRef = useRef("canvas");
        this.chart = null;
        useEffect(
            () => {
                this.draw();
            },
            () => [this.props.block, this.canvasRef.el]
        );
        onWillUnmount(() => this.destroy());
    }

    get isEmpty() {
        return !this.props.block.series.some((serie) => serie.data.some((value) => value));
    }

    get isDaily() {
        return this.props.block.key === "trend";
    }

    destroy() {
        if (this.chart) {
            this.chart.destroy();
            this.chart = null;
        }
    }

    draw() {
        this.destroy();
        const canvas = this.canvasRef.el;
        if (!canvas || this.isEmpty) {
            return;
        }
        const block = this.props.block;
        const round = block.chart_type === "doughnut";
        const horizontal = block.chart_type === "hbar";
        const style = getComputedStyle(canvas);
        const ink = style.getPropertyValue("--ga-muted").trim() || "#6b7788";
        const line = style.getPropertyValue("--ga-line").trim() || "#e3e8ef";
        const panel = style.getPropertyValue("--ga-panel").trim() || "#ffffff";
        const rtl = localization.direction === "rtl";
        const format = (value) => formatFigure(value, block.unit, this.props.currencyId);

        const labels = this.isDaily
            ? block.labels.map((iso) => formatDay(iso, "d MMM"))
            : block.labels;

        const datasets = block.series.map((serie, index) => {
            const perItem = round || (horizontal && block.series.length === 1);
            const colors = perItem
                ? serie.data.map((_value, i) => colorFor(serie.keys && serie.keys[i], i))
                : colorFor(serie.key, index);
            const dataset = {
                label: serie.name,
                data: serie.data,
                backgroundColor: colors,
                borderColor: round ? panel : colors,
                borderWidth: round ? 2 : block.chart_type === "line" ? 2 : 0,
            };
            if (block.chart_type === "line") {
                Object.assign(dataset, {
                    backgroundColor: colors,
                    // Monotone, so a smoothed line never dips below zero between two points.
                    cubicInterpolationMode: "monotone",
                    pointRadius: block.labels.length > 45 ? 0 : 2.5,
                    pointHoverRadius: 5,
                    fill: false,
                });
            } else if (!round) {
                Object.assign(dataset, { borderRadius: 4, maxBarThickness: 28 });
            }
            return dataset;
        });

        const scales = round
            ? {}
            : {
                  x: {
                      stacked: block.stacked,
                      beginAtZero: true,
                      reverse: rtl && !horizontal,
                      grid: { display: horizontal, color: line },
                      ticks: {
                          color: ink,
                          autoSkip: true,
                          maxRotation: 0,
                          callback: horizontal
                              ? (value) => format(value)
                              : function (value) {
                                    return this.getLabelForValue(value);
                                },
                      },
                  },
                  y: {
                      stacked: block.stacked,
                      beginAtZero: true,
                      position: rtl && !horizontal ? "right" : "left",
                      grid: { display: !horizontal, color: line },
                      ticks: {
                          color: ink,
                          precision: 0,
                          callback: horizontal
                              ? function (value) {
                                    return this.getLabelForValue(value);
                                }
                              : (value) => format(value),
                      },
                  },
              };

        this.chart = new Chart(canvas, {
            type: round ? "doughnut" : block.chart_type === "line" ? "line" : "bar",
            data: { labels, datasets },
            options: {
                indexAxis: horizontal ? "y" : "x",
                responsive: true,
                maintainAspectRatio: false,
                animation: { duration: 350 },
                cutout: round ? "62%" : undefined,
                interaction: round ? undefined : { mode: "index", intersect: false },
                scales,
                plugins: {
                    legend: {
                        display: round || block.series.length > 1,
                        position: "bottom",
                        rtl,
                        labels: { color: ink, boxWidth: 12, usePointStyle: true },
                    },
                    tooltip: {
                        rtl,
                        callbacks: {
                            label: (item) => {
                                const name = round ? item.label : item.dataset.label;
                                return ` ${name}: ${format(item.raw)}`;
                            },
                        },
                    },
                },
            },
        });
        canvas.onclick = (event) => this.onClick(event);
        canvas.onmousemove = (event) => {
            canvas.style.cursor = this.hasDomainAt(event) ? "pointer" : "default";
        };
    }

    elementAt(event) {
        if (!this.chart) {
            return null;
        }
        const round = this.props.block.chart_type === "doughnut";
        const elements = this.chart.getElementsAtEventForMode(
            event,
            round ? "nearest" : "index",
            { intersect: round },
            true
        );
        return elements.length ? elements : null;
    }

    hasDomainAt(event) {
        return Boolean(this.elementAt(event) && this.props.block.series.some((s) => s.domains));
    }

    onClick(event) {
        const elements = this.elementAt(event);
        if (!elements) {
            return;
        }
        const block = this.props.block;
        // A stacked day opens the segment under the pointer when there is one, and the first
        // series otherwise; the tooltip already listed what the column is made of.
        const precise = this.chart.getElementsAtEventForMode(
            event,
            "nearest",
            { intersect: true },
            true
        );
        const { datasetIndex, index } = precise.length ? precise[0] : elements[0];
        const serie = block.series[datasetIndex];
        if (!serie || !serie.domains || !serie.domains[index]) {
            return;
        }
        const label = this.isDaily
            ? `${serie.name} - ${formatDay(block.labels[index], "d MMM yyyy")}`
            : `${block.title} - ${block.labels[index]}`;
        this.props.onOpen(block.model, serie.domains[index], label);
    }

    get emptyText() {
        return _t("Nothing to show for this period.");
    }
}
