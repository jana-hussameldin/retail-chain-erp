import { _t } from "@web/core/l10n/translation";
import { formatFloat, formatInteger, formatMonetary } from "@web/views/fields/formatters";

/**
 * One figure as it reads on the page, the same way on a card, a tooltip, a table cell and the
 * exported file. Units are words after the number rather than symbols, so they survive a
 * right-to-left layout without the digits jumping to the wrong side.
 */
export function formatFigure(value, unit, currencyId) {
    // Not known is not zero: a figure that did not come back reads «—», never «0».
    if (value === null || value === undefined || Number.isNaN(value)) {
        return "—";
    }
    const number = value;
    switch (unit) {
        case "money":
            return formatMonetary(number, { currencyId, digits: [16, 2] });
        case "hours":
            return _t("%(value)s h", { value: formatFloat(number, { digits: [16, 1] }) });
        case "minutes":
            return _t("%(value)s min", { value: formatInteger(number) });
        case "days":
            return formatFloat(number, { digits: [16, 2], trailingZeros: false });
        case "percent":
            return `${formatFloat(number, { digits: [16, 1], trailingZeros: false })}%`;
        default:
            return Number.isInteger(number)
                ? formatInteger(number)
                : formatFloat(number, { digits: [16, 1], trailingZeros: false });
    }
}

/**
 * A day as a short label. Latin digits, like every figure Odoo's formatters print beside it: a
 * date in Arabic-Indic digits next to a count in Latin ones reads as two different systems.
 */
export function formatDay(iso, format) {
    return luxon.DateTime.fromISO(iso).reconfigure({ numberingSystem: "latn" }).toFormat(format);
}

/** A plain number for the exported file: no grouping, no currency, readable by a spreadsheet. */
export function rawFigure(value, unit) {
    const number = value || 0;
    return unit === "money" || unit === "days" ? number.toFixed(2) : String(number);
}

// A state keeps its colour on every chart of every page, so red means the same thing everywhere --
// and the same as on every other screen: the colours are the system's palette tokens
// (ar_hr/static/src/ui/rc_ui.scss), read when a chart is drawn so the dark mode gets its own.
const STATE_TOKENS = {
    ok: "--rc-ok-fill",
    processed: "--rc-ok-fill",
    matched: "--rc-ok-fill",
    approved: "--rc-ok-fill",
    roster: "--rc-tone-0",
    fixed: "--rc-info-fill",
    unset: "--rc-warn-fill",
    nopolicy: "--rc-bad-fill",
    permission: "--rc-manual-fill",
    warning: "--rc-warn-fill",
    draft: "--rc-warn-fill",
    proposed: "--rc-warn-fill",
    review: "--rc-manual-fill",
    deduction: "--rc-bad-fill",
    unmatched: "--rc-bad-fill",
    refused: "--rc-bad-fill",
    absent: "--rc-bad",
    error: "--rc-bad",
};
// The quiet states: no meaning of their own, so a grey.
const STATE_GREYS = { new: "#64748b", rest: "#98a2b3", none: "#98a2b3", not_eligible: "#cbd2dc" };
const SERIES_TOKENS = ["--rc-tone-0", "--rc-tone-1", "--rc-tone-2", "--rc-tone-3", "--rc-tone-4", "--rc-tone-5"];

function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export function colorFor(key, index) {
    if (key && STATE_GREYS[key]) {
        return STATE_GREYS[key];
    }
    return (key && STATE_TOKENS[key] && token(STATE_TOKENS[key]))
        || token(SERIES_TOKENS[index % SERIES_TOKENS.length]) || "#71639e";
}
