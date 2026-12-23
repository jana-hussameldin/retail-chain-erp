import { registry } from "@web/core/registry";

/**
 * Dates in the same digits as every figure. Odoo gives Arabic its own digits in dates alone
 * ("١٠ أكتوبر، ٦:٣٠ ص") while amounts, counts and percentages stay 0-9, so one card read in two
 * scripts. Runs after the localization service, which sets the digits from the language.
 */
registry.category("services").add("retail_latin_digits", {
    dependencies: ["localization"],
    start() {
        luxon.Settings.defaultNumberingSystem = "latn";
    },
});
