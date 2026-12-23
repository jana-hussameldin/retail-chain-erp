"""Bring the first leave year's carry-over up to the days it should have closed at.

Until this version the first year topped out at eleven months -- 19.25 days of 21 -- because the
months served were counted to the start of the year's last day. The
year-end cron stored that figure on every first-year row it opened: twelve rows on the copy of
production, all still awaiting a decision. Only a row awaiting a decision is corrected, and only
while it still holds exactly what the old count gave. A row HR has changed, or one already decided
or paid, is logged for HR and left alone -- and so is one whose cash request waits for the General
Manager, who approves the days he was shown, and one whose hire date has moved since the row was
opened.
"""
import logging

from dateutil.relativedelta import relativedelta

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    fixed = left = 0
    for row in env['retail.leave.carryover'].search([]):
        employee = row.employee_id
        if not employee.hire_date:
            continue
        if row.year_start != employee.hire_date:
            # A later year is none of this; a row opened before the first anniversary under some
            # other start is a hire date corrected since, and HR has to look at it.
            if row.year_start < employee.hire_date + relativedelta(years=1):
                left += 1
                _logger.warning(
                    "ar_leave: carry-over of %s starts %s but the hire date is now %s; left for "
                    "HR to check", employee.name, row.year_start, employee.hire_date)
            continue
        should = round(employee._retail_annual_balance_on(row.year_end), 2)
        if abs(row.days - should) <= 0.005:
            continue
        # What the eleven-month count stored: the same balance, one twelfth of the year short.
        full = employee._retail_annual_entitlement_on(row.year_end) or 0.0
        if row.state == 'pending' and row.gm_state != 'pending'                 and abs(row.days - (should - full / 12.0)) <= 0.005:
            row.days = should
            fixed += 1
        else:
            left += 1
            _logger.warning(
                "ar_leave: first-year carry-over of %s (%s to %s) holds %s days where %s is due; "
                "left for HR to correct", employee.name, row.year_start, row.year_end, row.days,
                should)
    _logger.info("ar_leave: first-year carry-over corrected on %d row(s), %d left for HR",
                 fixed, left)
