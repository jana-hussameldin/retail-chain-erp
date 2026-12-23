/** @odoo-module **/
// "Today" in a filter is Cairo's today. Odoo's context_today in a search filter read the date in
// UTC, three hours behind Egypt: from midnight to three in the morning every "today" filter held
// yesterday, and on the 21st "this financial month" still showed the month that had just closed.
// The server already reads today in the user's timezone; the screen now does the same, through
// luxon, which runs in the user's timezone.
import { PyDate } from "@web/core/py_js/py_date";
import { patch } from "@web/core/utils/patch";

patch(PyDate, {
    today() {
        const now = luxon.DateTime.local();
        return new PyDate(now.year, now.month, now.day);
    },
});
