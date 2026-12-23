"""What leave does to pay, under the work regulation and Labour Law 14/2025.

  * unpaid leave: the working days it covers are not paid
  * sick leave: the first 90 days at 75% of the wage, the
    next 90 at 85%, and unpaid once both are used --
    counted over the employee's year of service, from the hire anniversary. Annual leave moved to
    the calendar year; what sick leave pays was not part of that
  * unused annual leave HR decided to pay in cash: added to the next payslip
    at the daily wage, on a line of its own, and marked paid when that payslip is confirmed. Its
    tax is what it adds to the year, not the salary's rate annualised

Every other leave the regulation grants is paid in full, so it needs nothing here: the attendance
engine already records the day as leave rather than absence.

The figures are three more lines on the one fixed structure (hr_payroll_structure.RULES) and are
worked out beside the rest in _retail_pay, so the payslip, the report and the finance breakdown
read them from the same place.
"""
from datetime import timedelta

from odoo import fields, models

from odoo.addons.ar_leave.models.retail_gm_gaps import (
    RetailLeaveCarryoverGm as LeaveCarryover)


# (calendar days of sick leave in the year of service up to and including the day, share NOT paid)
SICK_TIERS = ((90, 0.25), (180, 0.15))
SICK_BEYOND = 1.0   # both tiers used: the day is unpaid


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    retail_unpaid_leave_days = fields.Float(
        string="Unpaid Leave Days", digits=(16, 2), compute='_compute_retail_pay',
        help="The calendar days of unpaid leave in this month, Fridays included.")
    retail_unpaid_month_days_difference = fields.Float(
        string="Month Days Difference", digits=(16, 2), compute='_compute_retail_pay',
        help="A month with unpaid leave pays the days kept -- neither unpaid leave nor an "
             "absence -- at most 30. This is what that adds to the unpaid leave days, or takes "
             "from them, for the month's length: +2 for one unpaid day in a 28-day month, -1 for "
             "two in a 31-day month.")
    retail_unpaid_leave_amount = fields.Monetary(
        string="Unpaid Leave", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_sick_leave_days = fields.Float(
        string="Sick Leave Days at Reduced Pay", digits=(16, 2), compute='_compute_retail_pay')
    retail_sick_leave_amount = fields.Monetary(
        string="Sick Leave Reduction", compute='_compute_retail_pay',
        currency_field='retail_currency_id',
        help="Labour Law 14/2025, Article 131, with the compensation the Social Insurance and "
             "Pensions Law 148/2019 sets: 75% of the daily wage for the first 90 days of sick "
             "leave in the year of service, 85% for the next 90, nothing after. This is the part "
             "not paid.")
    retail_leave_cash_days = fields.Float(
        string="Unused Leave Days Paid", digits=(16, 2), compute='_compute_retail_pay')
    retail_leave_cash_amount = fields.Monetary(
        string="Unused Annual Leave Paid", compute='_compute_retail_pay',
        currency_field='retail_currency_id')

    def _retail_leaves_in_period(self, xmlid):
        leave_type = self.env.ref(xmlid, raise_if_not_found=False)
        if not leave_type:
            return self.env['hr.leave']
        return self.env['hr.leave'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('holiday_status_id', '=', leave_type.id),
            ('state', '=', 'validate'),
            ('request_date_from', '<=', self.date_to), ('request_date_to', '>=', self.date_from),
        ])

    def _retail_leave_days(self, leaves):
        """The calendar days of the payslip period that `leaves` cover while the person was
        employed, one date each. Calendar days, Fridays included, because a day is the wage over
        30: over working days a week of unpaid leave took six thirtieths
        of a seven-day week."""
        days = []
        first, employed_last = self._retail_employed_span()
        for leave in leaves:
            day = max(leave.request_date_from, first)
            last = min(leave.request_date_to, employed_last)
            while day <= last:
                days.append(day)
                day += timedelta(days=1)
        return sorted(set(days))

    def _retail_whole_month_scale(self, days, paid_days):
        """1, unless `days` cover every day the person was employed in the period: then what
        they cost is the whole of the paid month, 30 days -- not 31 in a long month, which would
        take more than the wage, nor 28 in a short one, which would leave two days paid."""
        first, last = self._retail_employed_span()
        employed = (last - first).days + 1
        if days and employed > 0 and len(days) >= employed:
            return paid_days / len(days)
        return 1.0

    def _retail_sick_share_unpaid(self, day):
        """How much of `day`'s wage goes unpaid, from the sick days before it in the service year."""
        return self._retail_sick_shares_unpaid([day])[day]

    def _retail_sick_shares_unpaid(self, days):
        """{day: share of its wage unpaid} for `days`: one search per service year rather than one
        per sick day, the same count of sick dates up to each day."""
        employee = self.employee_id
        sick = self.env.ref('ar_leave.leave_type_sick', raise_if_not_found=False)
        by_year = {}
        for day in days:
            by_year.setdefault(employee._retail_service_year_of(day)[0], []).append(day)
        shares = {}
        for start, year_days in by_year.items():
            if not start:
                shares.update(dict.fromkeys(year_days, 0.0))
                continue
            last_day = max(year_days)
            leaves = self.env['hr.leave'].sudo().search([
                ('employee_id', '=', employee.id), ('holiday_status_id', '=', sick.id),
                ('state', '=', 'validate'),
                ('request_date_from', '<=', last_day), ('request_date_to', '>=', start),
            ]) if sick else self.env['hr.leave']
            dates = set()
            for leave in leaves:
                d = max(leave.request_date_from, start)
                while d <= min(leave.request_date_to, last_day):
                    dates.add(d)
                    d += timedelta(days=1)
            for day in year_days:
                count = sum(1 for d in dates if d <= day)
                shares[day] = next((share for limit, share in SICK_TIERS if count <= limit),
                                   SICK_BEYOND)
        return shares

    def _retail_leave_cash(self):
        return self.env['retail.leave.carryover'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('decision', '=', 'cash'),
            ('state', '=', 'decided'), ('paid', '=', False),
            '|', ('payslip_id', '=', False), ('payslip_id', '=', self._origin.id or 0),
        ])

    def _retail_pay(self):
        figures = super()._retail_pay()
        contract = self.contract_id.sudo()
        rate = figures.get('retail_daily_rate') or 0.0
        extra = {'retail_unpaid_leave_days': 0.0,
                 'retail_unpaid_month_days_difference': 0.0,
                 'retail_unpaid_leave_amount': 0.0,
                 'retail_sick_leave_days': 0.0, 'retail_sick_leave_amount': 0.0,
                 'retail_leave_cash_days': 0.0, 'retail_leave_cash_amount': 0.0}
        if not (contract and rate and self.employee_id and self.date_from and self.date_to):
            figures.update(extra)
            return figures

        paid_days = figures.get('retail_paid_working_days') or 0
        unpaid_days = self._retail_leave_days(
            self._retail_leaves_in_period('ar_leave.leave_type_unpaid'))
        # A month with unpaid leave pays the days kept, at most 30. Kept is every employed calendar
        # day that is neither unpaid leave nor a charged absence -- rest days, paid leave and
        # holidays included. Unpaid leave takes what the 30 paid days hold beyond them, less the
        # absent days, which the absence line already takes (a day each; their penalty share stays
        # as it is, and gives way at the net floor). Unpaid days taken off the 30 paid one day
        # worked in a 31-day month nothing, a 28-day month two days more than were worked, and 15
        # unpaid with 16 absent in a 31-day month more than the wage. A month without unpaid leave
        # is its 30 days whatever its length.
        unpaid_charged = 0.0
        if unpaid_days:
            absent = self._retail_attendance_days().filtered(lambda d: d.state == 'absent')
            first, last = self._retail_employed_span()
            employed = max((last - first).days + 1, 0)
            kept = max(employed - len(set(unpaid_days) | set(absent.mapped('date'))), 0)
            unpaid_charged = max(paid_days - min(kept, paid_days) - len(absent), 0.0)
        unpaid = round(unpaid_charged * rate, 2)

        # A sick day the attendance still charges as an absence -- sick leave approved after its
        # month closed, the day locked absent -- is charged once, by the absence line. Reduced here
        # as well it was charged twice, and HR's settlement task assumes this payslip took the
        # absence alone. The tier still counts every sick day of the service year
        # (_retail_sick_share_unpaid).
        absent_dates = set(self._retail_attendance_days().filtered(
            lambda d: d.state == 'absent').mapped('date'))
        sick_days = [day for day in self._retail_leave_days(
            self._retail_leaves_in_period('ar_leave.leave_type_sick'))
            if day not in absent_dates]
        sick_scale = self._retail_whole_month_scale(sick_days, paid_days)
        shares = self._retail_sick_shares_unpaid(sick_days)
        reduced = [(day, shares[day]) for day in sick_days]
        reduced = [(day, share) for day, share in reduced if share]
        sick = round(sum(share for _day, share in reduced) * sick_scale * rate, 2)

        cash_days = sum(self._retail_leave_cash().mapped('days'))
        cash = round(cash_days * rate, 2)

        extra.update({
            # The leave's own days, and beside them what the month's length makes of them: the
            # amount is the two together.
            'retail_unpaid_leave_days': float(len(unpaid_days)),
            'retail_unpaid_month_days_difference': round(
                unpaid_charged - len(unpaid_days), 2),
            'retail_unpaid_leave_amount': unpaid,
            'retail_sick_leave_days': round(len(reduced) * sick_scale, 2),
            'retail_sick_leave_amount': sick,
            'retail_leave_cash_days': cash_days,
            'retail_leave_cash_amount': cash,
        })
        if unpaid or sick or cash:
            taxable = max(figures['retail_taxable_amount'] + cash - unpaid - sick, 0.0)
            figures.update({
                'retail_gross_amount': round(figures['retail_gross_amount'] + cash, 2),
                'retail_taxable_amount': round(taxable, 2),
                'retail_income_tax': self._retail_tax_on(taxable, lump=cash),
                'retail_net_amount': round(
                    figures['retail_net_amount'] + cash - unpaid - sick, 2),
            })
        figures.update(extra)
        return figures

    def action_payslip_done(self):
        result = super().action_payslip_done()
        for payslip in self.filtered(lambda p: p.state == 'done'):
            payslip._retail_leave_cash().write({'paid': True, 'payslip_id': payslip.id})
        return result

    def _retail_release_settled(self):
        result = super()._retail_release_settled()
        self.env['retail.leave.carryover'].sudo().search(
            [('payslip_id', 'in', self.ids)]).write({'paid': False, 'payslip_id': False})
        return result


class RetailLeaveCarryover(models.Model):
    _inherit = 'retail.leave.carryover'
    # Cancelling a payslip unpays every carryover pointing at it, so repointing a paid one at
    # another payslip and cancelling that one would pay the days twice. Payroll sets it, by sudo.
    _retail_guarded_fields = LeaveCarryover._retail_guarded_fields + ('payslip_id',)

    payslip_id = fields.Many2one(
        'hr.payslip', readonly=True, copy=False, ondelete='set null',
        help="The payslip that paid these days in cash.")
