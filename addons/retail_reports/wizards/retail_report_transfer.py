"""Branch transfers: everybody moved to another branch, or sent to cover one, in the period --
from where, to where, from which day, and who recorded it -- grouped by the branch they went to.

A transfer touches two branches, so no branch-bound role opens it (house rule 10). HR records
transfers and is the only role the model itself lets read them; the operations manager has the last
word on moving people between branches, and the General Manager and senior management read every
branch's people. The report checks the role first and then reads with sudo, the way the Departures
report does.
"""
from odoo import _, fields, models
from odoo.exceptions import AccessError

TRANSFER_READERS = ('base.group_system', 'hr.group_hr_user', 'ar_hr.group_operations_manager',
                    'ar_hr.group_ceo', 'ar_hr.group_executive_viewer')


class RetailReportTransfer(models.TransientModel):
    _name = 'retail.report.transfer'
    _inherit = 'retail.report.wizard'
    _description = "Branch Transfers Report"
    _report_xmlid = 'retail_reports.action_report_transfer'
    _report_title = "Branch Transfers Report"
    _source_model = 'retail.employee.transfer'

    kind = fields.Selection(
        [('all', "Transfers and covers"), ('transfer', "Transfers only"),
         ('cover', "Covering another branch only")],
        string="Show", default='all', required=True,
        help="A transfer moves the person for good; covering leaves them in their own branch.")

    def _check_source(self):
        if not self._has_any(TRANSFER_READERS) and not self._given_every_report():
            raise AccessError(_("Branch transfers are read by HR, operations and senior "
                                "management only."))

    def _scope_domain(self):
        # Not _employee_domain: a transfer belongs to both its branches, and either one chosen
        # on the wizard should find it.
        domain = []
        if self.department_ids:
            under = self.department_ids.sudo()._retail_subtree().ids
            domain += ['|', ('from_department_id', 'in', under),
                       ('to_department_id', 'in', under)]
        if self.employee_ids:
            domain.append(('employee_id', 'in', self.employee_ids.ids))
        return domain

    def _status(self, transfer, today):
        if transfer.kind == 'cover':
            ended = transfer.date_end and transfer.date_end < today
            return _("Covered") if ended else _("Covering")
        return _("Moved") if transfer.applied else _("Waiting for its day")

    def _sheet(self):
        domain = [('date', '>=', self.date_from), ('date', '<=', self.date_to)]
        if self.kind != 'all':
            domain.append(('kind', '=', self.kind))
        transfers = self._reader('retail.employee.transfer').search(
            domain + self._scope_domain(), order='date, id')
        today = fields.Date.context_today(self)
        rows = []
        for transfer in transfers:
            employee = transfer.employee_id
            rows.append({
                '_branch': transfer.to_department_id, 'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '',
                'from': self._branch_of(transfer.from_department_id).name or '',
                'date': transfer.date, 'until': transfer.date_end or '',
                'kind': self._label(transfer, 'kind'),
                'state': self._status(transfer, today),
                'by': transfer.recorded_by_id.name or '',
            })
        groups, _totals = self._group_rows(rows)
        for group in groups:
            group['rows'].sort(key=lambda row: (row['date'], row['name']))
            group['subtotal'] = {'name': _("%(count)s in", count=len(group['rows']))}
        moves = transfers.filtered(lambda t: t.kind == 'transfer')
        covers = transfers - moves
        columns = [
            {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
            {'key': 'job', 'label': _("Job"), 'kind': 'text'},
            {'key': 'from', 'label': _("From"), 'kind': 'text'},
            {'key': 'date', 'label': _("Effective From"), 'kind': 'date'},
        ]
        if self.kind != 'transfer':
            columns.append({'key': 'until', 'label': _("Until"), 'kind': 'date'})
        if self.kind == 'all':
            columns.append({'key': 'kind', 'label': _("Type"), 'kind': 'text'})
        columns += [
            {'key': 'state', 'label': _("Status"), 'kind': 'text'},
            {'key': 'by', 'label': _("Recorded By"), 'kind': 'text'},
        ]
        return {
            'title': _("Branch Transfers Report"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Show"), self._label(self, 'kind'))],
            'cards': [
                {'label': _("Transfers"), 'value': len(moves)},
                {'label': _("Covers"), 'value': len(covers)},
                {'label': _("Employees"), 'value': len(transfers.employee_id)},
                {'label': _("Waiting for their day"),
                 'value': len(moves.filtered(lambda t: not t.applied))},
            ],
            'columns': columns, 'groups': groups,
            'empty': _("Nobody was transferred in this period."),
            'notes': [_("Grouped by the branch the person went to, counted by the day the move "
                        "takes effect. A branch chosen above finds the moves into it and out of "
                        "it. Transfers are recorded by HR; there is no separate approval, so the "
                        "last column is who recorded it.")],
            'signatures': [_("Prepared by"), _("HR Manager"), _("General Manager")],
        }


class ReportTransfer(models.AbstractModel):
    _name = 'report.retail_reports.report_transfer'
    _inherit = 'retail.report.parser'
    _description = "Branch Transfers Report Values"
    _wizard_model = 'retail.report.transfer'
