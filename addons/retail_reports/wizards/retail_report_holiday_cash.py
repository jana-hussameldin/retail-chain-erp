"""Official holiday balance paid in cash: every request HR raised in the period -- the person, the
balance year, the days, the amount paid for them, where the request stands, who sent it and who
decided it.

A request holds days, not money: the amount is the HOLIDAY_CASH line of the payslip that paid it,
shared between the requests that payslip paid by their days, and left empty until a payslip has
(house rule 8: no figure is worked out here). Who decided is read from the request's own tracked
state, since the request keeps only who sent it.

Money: HR, finance and the General Manager, the three ar_payroll lets read these requests. Senior
management has no access line on retail.holiday.cash.request, and a report does not open what
its source keeps shut, unless the owner gives the account the report's own group,
which opens it to a role that reads every branch. No branch role at all (house rule 10), group or
not.
"""
from odoo import _, fields, models


class RetailReportHolidayCash(models.TransientModel):
    _name = 'retail.report.holiday.cash'
    _inherit = 'retail.report.wizard'
    _description = "Holiday Balance Cash-out Report"
    _report_xmlid = 'retail_reports.action_report_holiday_cash'
    _report_title = "Holiday Balance Cash-out"
    _source_model = 'retail.holiday.cash.request'
    _access_group = 'retail_reports.group_report_holiday_cash'

    status = fields.Selection(
        [('approved', "Approved and paid"), ('all', "Every request")],
        string="Requests", default='approved', required=True,
        help="Every request includes drafts, those waiting for the General Manager and those he "
             "refused.")

    def _amounts(self, requests):
        """{request id: amount} for the paid requests, from the payslip line that paid them."""
        amounts = {}
        for payslip in requests.filtered(lambda r: r.state == 'paid').payslip_id:
            paid = self.env['retail.holiday.cash.request'].sudo().search(
                [('payslip_id', '=', payslip.id), ('state', '=', 'paid')])
            line = sum(payslip.sudo().line_ids.filtered(
                lambda l: l.code == 'HOLIDAY_CASH').mapped('total'))
            days = sum(paid.mapped('days'))
            for request in paid:
                amounts[request.id] = round(line * request.days / days, 2) if days else 0.0
        return amounts

    def _deciders(self, requests):
        """{request id: name} of whoever moved each request out of waiting for the General
        Manager. The tracking keeps the state's label in the language of whoever decided, so it is
        matched in every installed language."""
        Request = self.env['retail.holiday.cash.request']
        state = Request._fields['state']
        waiting = {dict(state._description_selection(Request.with_context(lang=code).env))[
            'to_approve'] for code, _name in self.env['res.lang'].get_installed()}
        field = self.env['ir.model.fields']._get(Request._name, 'state')
        trackings = self.env['mail.tracking.value'].sudo().search([
            ('field_id', '=', field.id), ('old_value_char', 'in', list(waiting)),
            ('mail_message_id.model', '=', Request._name),
            ('mail_message_id.res_id', 'in', requests.ids)], order='id')
        # The last decision wins: a refused request sent again and approved names the approver.
        return {tracking.mail_message_id.res_id: tracking.mail_message_id.author_id.name or ''
                for tracking in trackings}

    def _sheet(self):
        start, end = self._utc_bounds()
        states = ('approved', 'paid') if self.status == 'approved' \
            else ('draft', 'to_approve', 'approved', 'paid', 'refused')
        requests = self._reader('retail.holiday.cash.request').search(
            [('create_date', '>=', start), ('create_date', '<', end), ('state', 'in', states)]
            + self._employee_domain(), order='create_date, id')
        amounts = self._amounts(requests)
        deciders = self._deciders(requests)
        rows = []
        for request in requests:
            employee = request.employee_id.sudo()
            state = self._label(request, 'state')
            if request.state == 'refused' and request.gm_note:
                state = "%s: %s" % (state, request.gm_note)
            rows.append({
                '_branch': employee.department_id, 'name': employee.name,
                'requested': fields.Datetime.context_timestamp(self, request.create_date).date(),
                'year': str(request.year), 'days': request.days,
                'amount': amounts.get(request.id), 'state': state,
                'sent_by': request.requested_by_id.name or '',
                'decided_by': deciders.get(request.id, ''),
            })
        groups, totals = self._group_rows(rows, ['days', 'amount'])
        for group in groups:
            group['rows'].sort(key=lambda row: (row['name'], row['requested']))
        granted = requests.filtered(lambda r: r.state in ('approved', 'paid'))
        waiting = requests.filtered(lambda r: r.state == 'to_approve')
        return {
            'title': _("Holiday Balance Cash-out"),
            'department_line': _("Human Resources - Payroll"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Requests"), self._label(self, 'status'))],
            'cards': [
                {'label': _("Requests"), 'value': len(requests)},
                {'label': _("Days approved or paid"),
                 'value': '%g' % round(sum(granted.mapped('days')), 2)},
                # The requests on the sheet only: a payslip may also have paid one raised earlier.
                {'label': _("Amount paid"), 'value': totals['amount'] if totals else 0.0,
                 'kind': 'money'},
                {'label': _("Waiting for the General Manager"), 'value': len(waiting),
                 'tone': 'warn' if waiting else None},
            ],
            'columns': [
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'requested', 'label': _("Requested On"), 'kind': 'date'},
                {'key': 'year', 'label': _("Balance Year"), 'kind': 'text'},
                {'key': 'days', 'label': _("Days"), 'kind': 'number'},
                {'key': 'amount', 'label': _("Amount Paid"), 'kind': 'money'},
                {'key': 'state', 'label': _("Status"), 'kind': 'text'},
                {'key': 'sent_by', 'label': _("Sent By"), 'kind': 'text'},
                {'key': 'decided_by', 'label': _("Decided By"), 'kind': 'text'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No requests to pay the official holiday balance in this period."),
            'notes': [_("Requests raised in the period. The amount is what the payslip that paid "
                        "a request carried for it (a day's basic wage for each day); an approved "
                        "request is paid with the next payslip, and has no amount until then.")],
            'signatures': [_("Prepared by"), _("HR Manager"), _("Finance"),
                           _("General Manager")],
        }


class ReportHolidayCash(models.AbstractModel):
    _name = 'report.retail_reports.report_holiday_cash'
    _inherit = 'retail.report.parser'
    _description = "Holiday Balance Cash-out Report Values"
    _wizard_model = 'retail.report.holiday.cash'
