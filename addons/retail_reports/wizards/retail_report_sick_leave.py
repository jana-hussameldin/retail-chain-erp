"""Sick leave: every approved sick leave in the period, the days of it inside the period, the sick
days the person has had in the year of service by its last day there, and the pay band each of
those days falls in -- 75%, 85% or unpaid, Labour Law 14/2025 as ar_payroll pays it -- with the sick pay
an insured person owes back from social insurance (retail.sick.refund).

Each day's band is ar_payroll's own answer (hr.payslip._retail_sick_share_unpaid, asked day by
day) and the band columns are its own tiers (SICK_TIERS), so the sheet says what the payslip
deducts and follows any change to the tiers by itself.

The band is pay-derived and the leave is medical (house rule 10): HR, the General Manager and senior
management, who read pay and a person's file, and finance, which ar_payroll already lets read the
sick reduction on the payslip and the sick pay to recover from insurance.
"""
from datetime import timedelta

from odoo import _, models
from odoo.addons.ar_payroll.models.retail_leave_payroll import SICK_BEYOND, SICK_TIERS


class RetailReportSickLeave(models.TransientModel):
    _name = 'retail.report.sick.leave'
    _inherit = 'retail.report.wizard'
    _description = "Sick Leave Report"
    _report_xmlid = 'retail_reports.action_report_sick_leave'
    _report_title = "Sick Leave Report"
    _source_model = 'hr.leave'

    @staticmethod
    def _days(first, last):
        return [first + timedelta(days=n) for n in range((last - first).days + 1)]

    def _sick_days_by(self, employee, day, sick):
        """Calendar days of approved sick leave in the year of service containing `day`, up to it --
        the count the pay tiers run on -- or None with no hire date, hence no such year."""
        start, _end = employee._retail_service_year_of(day)
        if not start:
            return None
        dates = set()
        for leave in self.env['hr.leave'].sudo().search([
                ('employee_id', '=', employee.id), ('holiday_status_id', '=', sick.id),
                ('state', '=', 'validate'),
                ('request_date_from', '<=', day), ('request_date_to', '>=', start)]):
            dates.update(self._days(max(leave.request_date_from, start),
                                    min(leave.request_date_to, day)))
        return len(dates)

    def _band_label(self, share):
        if share >= SICK_BEYOND:
            return _("Unpaid")
        if not share:
            return _("Full Pay (No Hire Date)")
        return _("At %(paid)s", paid="%g%%" % round((1 - share) * 100, 2))

    def _sheet(self):
        sick = self.env.ref('ar_leave.leave_type_sick', raise_if_not_found=False)
        leaves = self._reader('hr.leave').search(
            [('holiday_status_id', '=', sick.id if sick else 0), ('state', '=', 'validate'),
             ('request_date_from', '<=', self.date_to), ('request_date_to', '>=', self.date_from)]
            # The branch the leave was taken in, not today's.
            + self._employee_domain(department_field='department_id'),
            order='request_date_from, id')
        # Full pay first (only somebody with no hire date gets it), then the tiers in the order
        # a year runs through them.
        shares = [0.0] + [share for _limit, share in SICK_TIERS] + [SICK_BEYOND]
        band_keys = {share: 'band_%s' % index for index, share in enumerate(shares)}
        rows = []
        for leave in leaves:
            employee = leave.employee_id.sudo()
            first = max(leave.request_date_from, self.date_from)
            last = min(leave.request_date_to, self.date_to)
            days = self._days(first, last)
            # A payslip that is never saved: the one place the share of a sick day is worked out.
            payslip = self.env['hr.payslip'].sudo().new({'employee_id': employee.id})
            row = {'_branch': leave.sudo().department_id or employee.department_id,
                   'name': employee.name,
                   'from': leave.request_date_from, 'to': leave.request_date_to,
                   'days': float(len(days)), 'in_year': self._sick_days_by(employee, last, sick),
                   **dict.fromkeys(band_keys.values(), 0.0)}
            for day in days:
                row[band_keys[payslip._retail_sick_share_unpaid(day)]] += 1
            rows.append(row)
        sums = ['days'] + list(band_keys.values())
        groups, totals = self._group_rows(rows, sums)
        for group in groups:
            group['rows'].sort(key=lambda row: (row['name'], row['from']))
        totals = totals or {}
        full_pay = band_keys[0.0]
        columns = [
            {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
            {'key': 'from', 'label': _("From"), 'kind': 'date'},
            {'key': 'to', 'label': _("To"), 'kind': 'date'},
            {'key': 'days', 'label': _("Days in Period"), 'kind': 'number'},
            {'key': 'in_year', 'label': _("Sick Days in Service Year"), 'kind': 'number'},
        ] + [{'key': band_keys[share], 'label': self._band_label(share), 'kind': 'number'}
             for share in shares
             if band_keys[share] != full_pay or totals.get(full_pay)]
        reduced = sum(totals.get(band_keys[share], 0) for _limit, share in SICK_TIERS)
        cards = [
            {'label': _("Sick leaves"), 'value': len(rows)},
            {'label': _("Employees"), 'value': len(leaves.employee_id)},
            {'label': _("Sick days in the period"), 'value': '%g' % totals.get('days', 0)},
            {'label': _("Days at reduced pay"), 'value': '%g' % reduced},
            {'label': _("Unpaid days"), 'value': '%g' % totals.get(band_keys[SICK_BEYOND], 0),
             'tone': 'bad' if totals.get(band_keys[SICK_BEYOND]) else None},
        ]
        notes = [_("Approved sick leave only, its days inside the period. Each day's band is the "
                   "payslip's: the sick days of the person's year of service (from the hire "
                   "anniversary) up to and including that day, in calendar days. Sick days in "
                   "service year is that count on the leave's last day in the period.")]
        # The branch the person was in when the payslip was made, as the payslip report reads it.
        refunds = self._in_chosen_branches_on(self._reader('retail.sick.refund').search(
            [('payslip_id.date_to', '>=', self.date_from),
             ('payslip_id.date_to', '<=', self.date_to)] + self._employee_domain(branches=False)),
            lambda refund: refund.payslip_id.date_to)
        if refunds:
            cards.append({'label': _("Sick pay to recover from insurance"),
                          'value': sum(refunds.mapped('amount')), 'kind': 'money'})
            notes.append(_("Insured people are paid in full through sick leave while the company "
                           "gives that benefit; what the bands above would have deducted is owed "
                           "back from their insurance compensation, on payslips ending in the "
                           "period."))
        return {
            'title': _("Sick Leave Report"),
            'department_line': _("Human Resources - Leave"),
            'filters': [self._period_filter(), *self._scope_filters()],
            'cards': cards,
            'columns': columns, 'groups': groups, 'totals': totals or None,
            'empty': _("No approved sick leave in this period."),
            'notes': notes,
        }


class ReportSickLeave(models.AbstractModel):
    _name = 'report.retail_reports.report_sick_leave'
    _inherit = 'retail.report.parser'
    _description = "Sick Leave Report Values"
    _wizard_model = 'retail.report.sick.leave'
