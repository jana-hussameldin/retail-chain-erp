import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { formatFigure, rawFigure } from "../format";

/** The branch report: one row per branch, a Total row, every cell opening its own records. */
export class AnalyticsBranchTable extends Component {
    static template = "retail_attendance_analytics.BranchTable";
    static props = {
        block: Object,
        currencyId: { type: [Number, Boolean], optional: true },
        periodLabel: String,
        onOpen: Function,
    };

    format(cell, column) {
        return formatFigure(cell.value, column.unit, this.props.currencyId);
    }

    /** The highest branch in a column is marked, so the row worth a question stands out. */
    isPeak(row, column) {
        const value = row.cells[column.key].value;
        if (!column.highlight || !value || this.props.block.rows.length < 2) {
            return false;
        }
        return this.props.block.rows.every((other) => other.cells[column.key].value <= value);
    }

    open(cell, column, rowName) {
        if (!cell.value) {
            return;
        }
        this.props.onOpen(column.model, cell.domain, `${column.label} - ${rowName}`);
    }

    get totalLabel() {
        return _t("Total");
    }

    /**
     * The table as a CSV file, with a byte-order mark so Excel reads the Arabic branch names as
     * UTF-8 instead of as mojibake. Built from the figures already on the page, so the file and
     * the screen cannot disagree.
     */
    exportCsv() {
        const { block } = this.props;
        const quote = (text) => `"${String(text).replace(/"/g, '""')}"`;
        const header = [_t("Branch"), ...block.columns.map((column) => column.label)];
        const lines = [header.map(quote).join(",")];
        const figures = (cells) => block.columns.map((c) => rawFigure(cells[c.key].value, c.unit));
        for (const row of block.rows) {
            lines.push([quote(row.name), ...figures(row.cells)].join(","));
        }
        lines.push([quote(this.totalLabel), ...figures(block.totals)].join(","));
        // CRLF between rows, as Excel expects, written as an escape: a raw line break inside the
        // quotes was a syntax error under debug=assets, and the minifier quietly turned it into ""
        // so the file came out as a single line.
        const blob = new Blob(["﻿" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = `${block.title} ${this.props.periodLabel}.csv`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(link.href);
    }
}
