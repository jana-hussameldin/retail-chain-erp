import { localization } from "@web/core/l10n/localization";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { FILLED, SmartSales, number } from "./smart_sales";

// The matrix, the bars and the drawings of features/charts.py: geometry only, every figure
// is the server's.

patch(SmartSales.prototype, {
    // ------------------------------------------------------------------ matrix and bars

    matrixMax(section) {
        return Math.max(1, ...section.rows.flatMap((row) => row.cells.map((v) => Math.abs(v || 0))));
    },

    // Quiet to busy runs lavender, orange, then the plum: the same scale on every matrix.
    heat(value, max, bands = null) {
        // Bands [low, high]: comfortable, busy or a queue (the invoices a cashier takes in an hour),
        // rather than a shade of how big the figure is. An empty cell stays plain.
        if (bands) {
            if (value === null || value === undefined) {
                return "";
            }
            const tone = value > bands[1] ? ["#b3261e", "#fff"] : value >= bands[0] ? ["#f6dfb8", "#6b3d00"] : ["#e6f2ea", "#1f5a37"];
            return `background: ${tone[0]}; color: ${tone[1]};`;
        }
        const share = max ? Math.min(1, Math.abs(value || 0) / max) : 0;
        const stops = [[244, 239, 247], [244, 137, 53], [113, 75, 103]];
        const [from, to, t] = share < 0.5 ? [stops[0], stops[1], share / 0.5] : [stops[1], stops[2], (share - 0.5) / 0.5];
        const rgb = from.map((c, i) => Math.round(c + (to[i] - c) * t));
        return `background: rgb(${rgb.join(", ")}); color: ${share > 0.42 ? "#fff" : "#4a3b47"};`;
    },

    barsMax(section) {
        return Math.max(1, ...section.rows.flatMap((row) => [Math.abs(row.now || 0), Math.abs(row.prev || 0)]));
    },

    bar(value, max) {
        return `height: ${max ? Math.max(value ? 1.5 : 0, (Math.abs(value || 0) / max) * 100) : 0}%;`;
    },

    barTitle(row, section) {
        const now = this.format(row.now, section.value_kind);
        return section.legend[1] ? `${row.label}: ${now} · ${this.format(row.prev, section.value_kind)}` : `${row.label}: ${now}`;
    },

    /**
     * The bar behind a figure: its share of the column's largest absolute value. Worked out once per
     * section and column, not on every redraw.
     */
    cellStyle(section, row, column, only = null) {
        const [key, , kind] = column;
        const value = row[key];
        // A drill draws one bar, under its net: a bar on every figure was noise.
        if (!FILLED.includes(kind) || typeof value !== "number" || !value || (only && key !== only)) {
            return "";
        }
        const max = this.columnMax(section, key);
        return max ? `--gss-fill: ${Math.min(100, (Math.abs(value) / max) * 100).toFixed(1)}%;` : "";
    },

    columnMax(section, key) {
        this.maxima = this.maxima || new WeakMap();
        let byKey = this.maxima.get(section);
        if (!byKey) {
            byKey = {};
            this.maxima.set(section, byKey);
        }
        if (!(key in byKey)) {
            byKey[key] = Math.max(0, ...section.rows.map((row) => (typeof row[key] === "number" ? Math.abs(row[key]) : 0)));
        }
        return byKey[key];
    },

    // Zaki's strip under the header: his first notes, the rest in his section below.
    get headline() {
        return (this.state.data && this.state.data.headline) || [];
    },

    toAdvice() {
        const target = document.querySelector(".gss_card_zaki");
        if (target) {
            target.scrollIntoView({ behavior: "smooth", block: "start" });
        }
    },

    noteClass(note) {
        return `gss_note_${note.tone || "info"}${note.drill || note.page ? " gss_click" : ""}`;
    },

    get emptyText() {
        return _t("Nothing in this selection.");
    },

    noteIcon(note) {
        return {
            bad: "fa-exclamation-circle",
            warn: "fa-exclamation-triangle",
            good: "fa-check-circle",
        }[note.tone] || "fa-info-circle";
    },

    // ------------------------------------------------------------------ the drawings (features/charts.py)

    get rtl() {
        return localization.direction === "rtl";
    },

    chartMax(section, key = "value") {
        return Math.max(1, ...section.rows.map((row) => Math.abs(row[key] || 0)));
    },

    // A bar's length against the largest of its chart, never a hair for a figure that is not zero.
    barWidth(value, max) {
        return `width: ${max ? Math.max(value ? 2 : 0, (Math.abs(value || 0) / max) * 100) : 0}%;`;
    },

    rowTitle(row, section) {
        return `${row.label}: ${this.format(row.value, section.value_kind)}`;
    },

    /**
     * The curve: the day's line and its normal as SVG paths over a 1000 x 300 box, each hour at the
     * middle of its column so the clickable columns over it line up. Right to left in Arabic, as
     * the day-by-day columns read. An hour not reached yet (null) ends the line.
     */
    curve(section) {
        const rows = section.rows;
        const max = Math.max(1, ...rows.flatMap((r) => [r.value || 0, r.normal || 0]));
        const n = rows.length || 1;
        const x = (i) => {
            const at = ((i + 0.5) / n) * 1000;
            return this.rtl ? 1000 - at : at;
        };
        const y = (v) => 290 - (Math.max(0, v) / max) * 270;
        const path = (key) => {
            let d = "";
            let open = false;
            rows.forEach((row, i) => {
                const v = row[key];
                if (v === null || v === undefined) {
                    open = false;
                    return;
                }
                d += `${open ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)} `;
                open = true;
            });
            return d.trim();
        };
        const line = path("value");
        const reached = rows.map((r, i) => [r, i]).filter(([r]) => r.value !== null && r.value !== undefined);
        const area = reached.length
            ? `${line} L${x(reached[reached.length - 1][1]).toFixed(1)},290 L${x(reached[0][1]).toFixed(1)},290 Z`
            : "";
        return { line, area, normal: path("normal") };
    },

    /**
     * The tiles: a squarified layout of the rows, the biggest first, in percent of the box, so no
     * tile becomes a sliver. In Arabic the biggest sits at the top right, where the eye starts.
     */
    tiles(section) {
        const rows = section.rows.filter((r) => r.value > 0);
        const total = rows.reduce((sum, r) => sum + r.value, 0);
        const shades = rows.map((r) => r.shade).filter((v) => typeof v === "number");
        // From no margin up: a department under its cost (a wrong cost, mostly) is outlined in red
        // instead of stretching the scale until every other tile reads the same.
        const low = Math.max(0, Math.min(...shades));
        const high = Math.max(...shades);
        // Laid out in the box's own proportions (about 1.6 wide to 1 high, .gss_tiles), then put in
        // percent of it.
        const W = 160;
        const H = 100;
        const out = [];
        let box = { x: 0, y: 0, w: W, h: H };
        let queue = rows.map((r) => ({ row: r, area: (r.value / total) * W * H }));
        const worst = (group, side) => {
            const sum = group.reduce((s, t) => s + t.area, 0);
            const big = Math.max(...group.map((t) => t.area));
            const small = Math.min(...group.map((t) => t.area));
            return Math.max((side * side * big) / (sum * sum), (sum * sum) / (side * side * small));
        };
        while (queue.length) {
            // A column along the shorter side of what is left.
            const wide = box.w >= box.h;
            const side = wide ? box.h : box.w;
            const group = [queue[0]];
            let i = 1;
            while (i < queue.length && worst([...group, queue[i]], side) <= worst(group, side)) {
                group.push(queue[i]);
                i++;
            }
            queue = queue.slice(i);
            const sum = group.reduce((s, t) => s + t.area, 0);
            const thick = wide ? sum / box.h : sum / box.w;
            let at = 0;
            for (const t of group) {
                const len = wide ? (t.area / sum) * box.h : (t.area / sum) * box.w;
                const rect = wide
                    ? { x: box.x, y: box.y + at, w: thick, h: len }
                    : { x: box.x + at, y: box.y, w: len, h: thick };
                at += len;
                const shade =
                    typeof t.row.shade === "number" && high > low
                        ? Math.max(0, Math.min(1, (t.row.shade - low) / (high - low)))
                        : 0.5;
                out.push({
                    row: t.row,
                    rect: { x: (rect.x / W) * 100, y: (rect.y / H) * 100, w: (rect.w / W) * 100, h: (rect.h / H) * 100 },
                    shade,
                });
            }
            box = wide
                ? { x: box.x + thick, y: box.y, w: box.w - thick, h: box.h }
                : { x: box.x, y: box.y + thick, w: box.w, h: box.h - thick };
        }
        return out.map(({ row, rect, shade }) => ({
            row,
            small: rect.w < 9 || rect.h < 13,
            style:
                `${this.rtl ? "right" : "left"}: ${rect.x}%; top: ${rect.y}%; width: ${rect.w}%; height: ${rect.h}%;` +
                ` --gss-shade: ${(0.15 + shade * 0.85).toFixed(2)}; color: ${shade > 0.45 ? "#fff" : "var(--gss-ink)"};`,
        }));
    },

    // A small line of a branch's last days, in a 100 x 30 box.
    spark(series) {
        const max = Math.max(1, ...series.map((v) => v || 0));
        const n = series.length;
        return series
            .map((v, i) => {
                const at = n > 1 ? (i / (n - 1)) * 100 : 50;
                return `${(this.rtl ? 100 - at : at).toFixed(1)},${(28 - ((v || 0) / max) * 26).toFixed(1)}`;
            })
            .join(" ");
    },

    // A ring's arc: its value out of `max`, on a circle of radius 26 (a circumference of 163.4).
    ringDash(row) {
        const share = row.max ? Math.max(0, Math.min(1, (row.value || 0) / row.max)) : 0;
        return `${(share * 163.4).toFixed(1)} 163.4`;
    },

    // The waterfall: a total stands on the floor, a step down hangs from the total before it.
    steps(section) {
        const max = Math.max(1, ...section.rows.map((r) => Math.abs(r.value || 0)));
        let level = 0;
        return section.rows.map((row) => {
            const v = row.value || 0;
            const [from, to] = row.step === "down" ? [level - v, level] : [0, v];
            level = row.step === "down" ? level - v : v;
            const low = Math.max(0, Math.min(from, to));
            const high = Math.max(0, Math.max(from, to));
            return { row, style: `bottom: ${(low / max) * 100}%; height: ${Math.max(1, ((high - low) / max) * 100)}%;` };
        });
    },
});
