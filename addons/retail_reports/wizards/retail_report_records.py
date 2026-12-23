"""Print any list on the company's letterhead.

From the Action menu of the screens that had no report of their own, the rows chosen -- or every
row the list holds -- print on the shared layout, PDF or Excel, grouped by branch with a subtotal
per branch and a total. The columns are the list's own, as the person printing sees it: the list
view is read for them, so a column their groups hide is not printed, and a field they may not read
is left out on top of that. The rows are read as them too: the record rules that hold a branch
manager to his branch hold the printed page (house rule 10). Nothing is read with sudo.
"""
from lxml import etree

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.retail_report_docx import sheet_docx_download
from ..models.retail_report_xlsx import xlsx_download

NUMERIC = ('integer', 'float', 'monetary')
KIND = {'monetary': 'money', 'integer': 'number', 'float': 'number', 'date': 'date'}
# Portrait A4 takes no more columns than this; the rest would be unreadable.
MAX_COLUMNS = 10
# Ten thousand rows is a book, not a report: a list that long is meant for its Excel export.
MAX_ROWS = 10000


class RetailReportRecords(models.TransientModel):
    _name = 'retail.report.records'
    _description = "Print a List"

    res_model = fields.Char(required=True, readonly=True)
    record_ids = fields.Json(readonly=True)
    title = fields.Char(string="Title", required=True)
    output_format = fields.Selection([('pdf', "PDF"), ('xlsx', "Excel"), ('docx', "Word")],
                                     string="Format", default='pdf', required=True)
    ink = fields.Selection([('bw', "Black and white"), ('colour', "Colour")], string="Ink", default='bw',
                           required=True)
    row_count = fields.Integer(compute='_compute_row_count', string="Rows")

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        context = self.env.context
        model = context.get('active_model')
        if model and model in self.env:
            if context.get('active_domain') is not None and not context.get('active_ids'):
                ids = self.env[model].search(context['active_domain'], limit=MAX_ROWS).ids
            else:
                ids = context.get('active_ids') or []
            values.update(res_model=model, record_ids=ids,
                          title=self.env['ir.model']._get(model).name or model)
        return values

    @api.depends('record_ids')
    def _compute_row_count(self):
        for wizard in self:
            wizard.row_count = len(wizard.record_ids or [])

    # ------------------------------------------------------------------ what is printed

    def _records(self):
        """The rows, as the person printing may read them."""
        self.ensure_one()
        # A search, not a browse: the record rules leave out whatever this person may not read.
        # Archived ones too: they were picked on the list, a refused applicant for one.
        return self.env[self.res_model].with_context(active_test=False).search([('id', 'in', self.record_ids or [])])

    def _columns(self):
        """The list view's own columns for this user: its visible fields, in order."""
        Model = self.env[self.res_model]
        arch = Model.get_views([(False, 'list')])['views']['list']['arch']
        root = etree.fromstring(arch)
        columns = []
        for node in root.iterchildren('field'):
            name = node.get('name')
            field = Model._fields.get(name)
            if not field or node.get('column_invisible') in ('1', 'True', 'true') \
                    or node.get('invisible') in ('1', 'True', 'true') \
                    or node.get('optional') == 'hide' or node.get('widget') == 'handle' \
                    or field.type in ('one2many', 'many2many', 'binary', 'html', 'json') \
                    or not Model._has_field_access(field, 'read'):
                continue
            columns.append({'key': name, 'label': node.get('string') or field._description_string(self.env),
                            'kind': KIND.get(field.type, 'text'), 'type': field.type})
            if len(columns) == MAX_COLUMNS:
                break
        return columns

    @staticmethod
    def _value(record, column):
        value = record[column['key']]
        kind = column['type']
        if kind in NUMERIC or kind == 'date':
            return value or (0 if kind in NUMERIC else False)
        if kind == 'datetime':
            return fields.Datetime.context_timestamp(record, value).strftime('%Y-%m-%d %H:%M') \
                if value else ''
        if kind == 'boolean':
            return '✓' if value else ''
        if kind == 'selection':
            return dict(record._fields[column['key']]._description_selection(record.env)).get(
                value, '') if value else ''
        if kind == 'many2one':
            return value.display_name or ''
        return value or ''

    def _branch(self, record):
        """The branch a row belongs to, for grouping: its own, else its employee's."""
        department = record['department_id'] if 'department_id' in record._fields \
            and record._fields['department_id'].comodel_name == 'hr.department' else False
        if not department and 'employee_id' in record._fields:
            employee = record['employee_id']
            department = employee.department_id if employee else False
        if not department:
            return False
        root = self.env.ref('ar_hr.branches_department', raise_if_not_found=False)
        node = department
        while node.parent_id and node.parent_id != root:
            node = node.parent_id
        return node

    def _sheet_values(self):
        self.ensure_one()
        records = self._records()
        if not records:
            raise UserError(_("Nothing to print: choose rows on the list, or print the whole "
                              "list from its Action menu."))
        columns = self._columns()
        sums = [c['key'] for c in columns if c['type'] in ('monetary', 'float')]
        groups = {}
        for record in records:
            branch = self._branch(record)
            key = branch.id if branch else 0
            groups.setdefault(key, {'name': branch.name if branch else _("No branch"),
                                    'rows': []})
            groups[key]['rows'].append({c['key']: self._value(record, c) for c in columns})
        ordered = sorted(groups.values(), key=lambda group: group['name'] or '')
        for group in ordered:
            group['subtotal'] = {key: sum(row.get(key) or 0 for row in group['rows'])
                                 for key in sums} if sums else None
        totals = {key: sum(group['subtotal'][key] for group in ordered)
                  for key in sums} if sums else None
        today = fields.Date.context_today(self)
        return {
            'title': self.title, 'department_line': _("Human Resources"),
            'filters': [(_("Rows"), len(records)), (_("Printed"), fields.Date.to_string(today))],
            'cards': [], 'columns': [{k: c[k] for k in ('key', 'label', 'kind')} for c in columns],
            'groups': ordered if len(ordered) > 1 or ordered[0]['name'] != _("No branch") else
            [dict(ordered[0], name=False)],
            'totals': totals, 'empty': _("Nothing to print."), 'notes': [],
            'signatures': [_("Prepared by"), _("HR Manager")],
            'printed_on': today, 'prepared_by': self.env.user.name, 'ink': self.ink,
            'currency': self.env.company.currency_id,
        }

    # ------------------------------------------------------------------ buttons

    def action_print(self):
        self.ensure_one()
        if self.output_format == 'xlsx':
            return xlsx_download(self, self._sheet_values(), "%s.xlsx" % self.title)
        if self.output_format == 'docx':
            return sheet_docx_download(self, self._sheet_values(), "%s.docx" % self.title)
        return self.env.ref('retail_reports.action_report_records').report_action(
            self, config=False)


class ReportRecords(models.AbstractModel):
    _name = 'report.retail_reports.report_records'
    _inherit = 'retail.report.parser'
    _description = "Print a List Values"
    _wizard_model = 'retail.report.records'
