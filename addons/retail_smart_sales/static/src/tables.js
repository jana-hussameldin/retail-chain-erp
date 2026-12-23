import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { SmartSales } from "./smart_sales";

// The tables' look: one quiet card, a change as a coloured pill, a row's tone as a bar at its edge,
// and chips that show only the rows of one tone. Every page and drill draws its tables with
// retail_smart_sales.Table, so this is the one place they change.

// Kinds whose figure is a change, read as a pill: green up, red down.
const PILLS = ["delta", "signed_money", "signed_amount"];
// Fewer rows than this are read at a glance, without chips.
const CHIPS_FROM = 6;
const TONES = ["bad", "warn", "good"];

patch(SmartSales.prototype, {
    pillKind(row, column) {
        return PILLS.includes(column[2]) && typeof row[column[0]] === "number";
    },

    toneLabels() {
        return { bad: _t("Needs a look"), warn: _t("Watch"), good: _t("Good") };
    },

    /** [{tone, label, count}] for a table whose rows carry two tones or more, «All» first; else []. */
    toneChips(section) {
        if (section.filter_by || section.cards || !section.rows || section.rows.length < CHIPS_FROM) {
            return [];
        }
        const counts = {};
        for (const row of section.rows) {
            if (row.tone && !row.total_row) {
                counts[row.tone] = (counts[row.tone] || 0) + 1;
            }
        }
        const tones = TONES.filter((tone) => counts[tone]);
        const toned = tones.reduce((sum, tone) => sum + counts[tone], 0);
        if (!tones.length || (tones.length === 1 && toned === section.rows.length)) {
            return [];
        }
        const labels = this.toneLabels();
        return [
            { tone: null, label: _t("All"), count: section.rows.filter((row) => !row.total_row).length },
            ...tones.map((tone) => ({ tone, label: labels[tone], count: counts[tone] })),
        ];
    },

    toneOn(section) {
        return this.state.rowFilter[this.toneKey(section)] || null;
    },

    setTone(section, tone) {
        this.state.rowFilter[this.toneKey(section)] = tone;
    },

    // A drill's tables carry a title, not always a key.
    toneKey(section) {
        return "tone:" + (section.key || section.title);
    },

    rowsOf(section) {
        const rows = super.rowsOf(section);
        const tone = this.toneOn(section);
        return tone ? rows.filter((row) => row.tone === tone || row.total_row) : rows;
    },
});
