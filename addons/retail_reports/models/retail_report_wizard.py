"""What every report wizard of the Reports app shares: the period, the branch and employee pickers,
who reads what, and the one shape a printed sheet takes.

A report here never decides anything. A branch-bound printer (a branch accountant)
reads AS HIMSELF, so the record rules that hold him to his own branch hold the printed page too,
and on top of that he is held to the branches he manages in Python (defence in depth: a rule
added for some other screen must not widen a printed sheet). House rule 10 columns -- money, codes,
dates of a contract -- are left out when the sheet is built, not merely hidden by the template, so
/report/html/... cannot leak them either.

Every wizard returns one dict from _sheet and the shared template lays it out:

    title, department_line, filters [(label, value)],
    cards [{label, value, tone, sub, delta, delta_tone, number, number_kind}],
    caption, caption_sub (the table's own title and line), columns [{key, label, kind}],
    groups [{name, rows, subtotal}] (a row's '_tone' colours it), totals, empty, notes,
    signatures [label], printed_on, prepared_by
"""
import base64
import io
import re
from datetime import datetime, time, timedelta

import pytz
import xlsxwriter

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from odoo.addons.ar_payroll.models.hr_version import HrVersion

from .retail_report_docx import sheet_docx_download
from .retail_report_xlsx import xlsx_download

# The roles that read every branch. Anybody else reaching a report (a branch
# accountant) is held to the branches they answer for.
READ_ALL_GROUPS = ('base.group_system', 'hr.group_hr_user', 'ar_hr.group_operations_manager',
                   'ar_hr.group_finance_manager', 'ar_hr.group_ceo', 'ar_hr.group_executive_viewer')
# A person's file beyond name and job -- code, hire date, departure (house rule 10).
PERSONAL_GROUPS = ('base.group_system', 'hr.group_hr_user', 'ar_hr.group_ceo',
                   'ar_hr.group_executive_viewer')
# Cash or bank is on the contract, read by the roles that read its pay: a report shows it to the
# same people the contract does, finance among them.
PAYMENT_GROUPS = ('base.group_system', *HrVersion._PAY_READERS.split(','))
# Cards printed side by side before the next row starts: as many as a landscape page holds legibly.
CARDS_A_ROW = 8


class RetailReportWizard(models.AbstractModel):
    _name = 'retail.report.wizard'
    _description = "Report Wizard (shared)"

    # Set by every concrete wizard.
    _report_xmlid = None
    _report_title = None
    # The model the figures are read from; a report the printer may not read refuses to print
    # rather than print an empty sheet that looks like "nothing happened".
    _source_model = None
    # The report's own access group, for a report the owner gives to an account himself on top of
    # its role. It opens the report and nothing else: who it reads stays the role's.
    _access_group = None

    date_from = fields.Date(
        string="From", required=True,
        default=lambda self: self.env.company._retail_financial_month()[0])
    date_to = fields.Date(
        string="To", required=True,
        default=lambda self: self.env.company._retail_financial_month()[1])
    branch_domain = fields.Binary(compute='_compute_branch_domain')
    department_ids = fields.Many2many(
        'hr.department', string="Branches",
        help="Only these branches, with everything under them. Empty means every branch you may "
             "see.")
    employee_domain = fields.Binary(compute='_compute_employee_domain')
    employee_ids = fields.Many2many(
        'hr.employee', string="Employees",
        # A person who left is archived: without this the list reads empty and the report is
        # everybody's.
        context={'active_test': False},
        help="Only these people. Empty means everyone in the branches above.")
    # Every report in either form, built from the one sheet. Black and white stays the default;
    # colour is asked for per print.
    ink = fields.Selection([('bw', "Black and white"), ('colour', "Colour")], string="Ink", default='bw',
                           required=True)
    # Word on top: the same sheet on the same letterhead, for a page HR still edits before it is
    # signed.
    output_format = fields.Selection(
        [('pdf', "PDF"), ('xlsx', "Excel"), ('docx', "Word")], string="Format", default='pdf',
        required=True,
        help="PDF to print and sign; Excel to sort, filter and total, with each branch's people "
             "under it; Word to edit before printing.")

    @api.depends_context('uid')
    def _compute_branch_domain(self):
        domain = self.env['hr.department']._retail_branches_domain()
        bound = self._bound_departments()
        if bound is not None:
            domain = ['&', ('id', 'in', bound.ids)] + domain
        for record in self:
            record.branch_domain = domain

    @api.depends('department_ids')
    def _compute_employee_domain(self):
        for record in self:
            record.employee_domain = (
                [('department_id', 'child_of', record.department_ids.ids)]
                if record.department_ids else [])

    @api.onchange('department_ids')
    def _onchange_department_ids_drop_outsiders(self):
        """Somebody picked earlier who is outside the branches now chosen would be printed under
        a branch nobody asked for, or silently not at all."""
        if self.department_ids and self.employee_ids:
            under = self.department_ids.sudo()._retail_subtree()
            self.employee_ids = self.employee_ids.filtered(
                lambda employee: employee.sudo().department_id in under)

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for record in self:
            if record.date_from and record.date_to and record.date_to < record.date_from:
                raise ValidationError(_("The end of the period is before its start."))

    # ------------------------------------------------------------------ the period buttons

    def _reopen(self):
        # The class constant is English; the dialog stays in the printer's language.
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': self.env._(self._report_title)}

    def action_current_month(self):
        self.ensure_one()
        date_from, date_to = self.env.company._retail_financial_month()
        self.write({'date_from': date_from, 'date_to': date_to})
        return self._reopen()

    def action_previous_month(self):
        self.ensure_one()
        start, _end = self.env.company._retail_financial_month()
        date_from, date_to = self.env.company._retail_financial_month(
            start - timedelta(days=1))
        self.write({'date_from': date_from, 'date_to': date_to})
        return self._reopen()

    # ------------------------------------------------------------------ who reads what

    @api.model
    def _has_any(self, groups):
        user = self.env.user
        return any(user.has_group(group) for group in groups)

    @api.model
    def _given_every_report(self):
        """Every report, given by role, counts only on a role that reads every
        branch: a branch accountant ticked with it keeps his branch and house rule 10."""
        return (self.env.user.has_group('retail_reports.group_report_all')
                and self._bound_departments() is None)

    @api.model
    def _may_read_personal(self):
        return self._has_any(PERSONAL_GROUPS)

    @api.model
    def _may_read_payment(self):
        return self._has_any(PAYMENT_GROUPS)

    @staticmethod
    def _paid_by(version):
        """'cash', 'bank_transfer', or False when the contract does not say."""
        return version.sudo().retail_payment_method or False

    def _paid_by_on(self, employees, day=None):
        """Each person's way of being paid by the contract version of `day`, else today's."""
        return {employee.id: self._paid_by(
            (employee._get_version(day) if day else None) or employee.version_id)
            for employee in employees}

    def _retail_unit_domain(self):
        """The sections a work-unit picker offers: what sits under a branch (or head office),
        never a branch itself nor the branches' root, inside the chosen branches and the reader's
        own. The fingerprint report's picker had it; the salary receipt sheet's offered every
        department, branches and «الفروع» included."""
        self.ensure_one()
        leaves = [('parent_id', '!=', False)]
        if self.department_ids:
            leaves.append(('id', 'child_of', self.department_ids.ids))
        bound = self._bound_departments()
        if bound is not None:
            leaves.append(('id', 'in', bound._retail_subtree().ids))
        branches = self.env['hr.department']._retail_branches_domain()
        return ['&'] * len(leaves) + ['!'] + branches + leaves

    @api.model
    def _bound_departments(self):
        """The departments a branch-bound printer answers for, or None for a role that reads every
        branch. Empty means nothing: an account linked to no branch prints an empty sheet, never
        the whole company."""
        if self._has_any(READ_ALL_GROUPS):
            return None
        user = self.env.user
        departments = self.env['hr.department']
        employee = user._retail_own_employee()
        if 'retail_charge_scope_ids' in employee._fields and user.has_group(
                'ar_payroll.group_branch_accountant'):
            departments = employee.retail_charge_scope_ids
        return departments.sudo()

    def _reader(self, model):
        """`model` for reading the figures, across every company the printer belongs to: each
        branch is a company of its own here, and a sheet for "all branches" printed with one
        company ticked in the switcher would otherwise read as that branch alone.

        A branch-bound printer reads as himself, so the record rules hold him to his branch. A
        role that reads every branch reads with sudo: the General Manager, senior management and
        HR hold no record rule on attendance or leave beyond their own (those were written for
        the screens, where they decide nothing), and printed the company's overtime as an empty
        sheet. What each of them may open is decided by the report's own access lines, and the
        columns they may not read (pay) are decided per column, as themselves."""
        records = self.env[model].with_context(
            allowed_company_ids=self.env.user.company_ids.ids, active_test=False)
        return records.sudo() if self._bound_departments() is None else records

    def _employee_domain(self, field='employee_id', department_field=None, branches=True):
        """The chosen scope as a domain on `field`, the employee of whatever is read (None when
        the employees themselves are read). `department_field` names the record's own stored
        department when it has one: a branch accountant may not read employees, and a domain
        walking employee_id.department_id is refused for him. `branches=False` leaves the chosen
        branches out, for a report that keeps them with _in_chosen_branches_on."""
        self.ensure_one()
        department = department_field or (field + '.department_id' if field else 'department_id')
        domain = []
        if self.department_ids and branches:
            domain.append((department, 'in', self.department_ids.sudo()._retail_subtree().ids))
        if self.employee_ids:
            domain.append((field or 'id', 'in', self.employee_ids.ids))
        bound = self._bound_departments()
        if bound is not None:
            domain.append((department, 'in', bound.ids))
        return domain

    def _in_chosen_branches_on(self, records, day):
        """`records` whose employee was in the chosen branches on `day(record)`: the branch a
        sheet groups them under. Today's branch would drop a person moved since from his old
        branch's sheet and print him on the new one's."""
        self.ensure_one()
        if not self.department_ids:
            return records
        chosen = self.department_ids.sudo()._retail_subtree()
        return records.filtered(
            lambda record: record.sudo().employee_id._retail_filed_department_on(day(record))
            in chosen)

    def _check_source(self):
        if not self._source_model or self.env[self._source_model].has_access('read'):
            return
        granted = [group for group in (self._access_group, 'retail_reports.group_report_all')
                   if group]
        if any(self.env.user.has_group(group) for group in granted):
            # The owner's tick, or a role given every report, stands in for the access line the source lacks, but only for a
            # role that reads every branch. A branch accountant or an account with no role keeps
            # what the source gives him: these reports are pay derived or read every branch, and
            # the tick is not a way around house rule 10.
            if self._bound_departments() is None:
                return
            raise AccessError(_(
                "This report was given to your account, but it is printed only by an account that "
                "reads every branch: HR, operations, finance, the General Manager or senior "
                "management."))
        raise AccessError(_("You may not read the records this report is made from."))

    # ------------------------------------------------------------------ helpers for the sheet

    def _utc_bounds(self):
        """The period as naive UTC datetimes covering whole days in the printer's own time zone,
        for fields stored as datetimes (a check-in at 01:00 Cairo is the evening before in UTC)."""
        self.ensure_one()
        tz = pytz.timezone(self.env.user.tz or 'Africa/Cairo')
        start = tz.localize(datetime.combine(self.date_from, time.min))
        end = tz.localize(datetime.combine(self.date_to + timedelta(days=1), time.min))
        return (start.astimezone(pytz.utc).replace(tzinfo=None),
                end.astimezone(pytz.utc).replace(tzinfo=None))

    def _branch_of(self, department):
        """The node just under the branches root: a section ("Tills") is not a branch, and a
        sheet that listed it as one would split one branch's total in three."""
        # The cached id: env.ref checks the record exists, a query a row.
        root = self.env['ir.model.data']._xmlid_to_res_id(
            'ar_hr.branches_department', raise_if_not_found=False)
        node = department.sudo()
        while node.parent_id and node.parent_id.id != root:
            node = node.parent_id
        return node

    @staticmethod
    def _label(record, field_name):
        field = record._fields[field_name]
        return dict(field._description_selection(record.env)).get(record[field_name], '')

    def _period_filter(self):
        return (_("Period"), "%s - %s" % (fields.Date.to_string(self.date_from),
                                          fields.Date.to_string(self.date_to)))

    def _scope_filters(self):
        self.ensure_one()
        # The ids come from the client: a branch-bound printer is shown only the names of the
        # branches and people they answer for, as _employee_domain holds the figures.
        departments = self.department_ids.sudo()
        people = self.employee_ids.sudo()
        bound = self._bound_departments()
        if bound is not None:
            departments = departments.filtered(lambda department: department in bound)
            people = people.filtered(lambda employee: employee.department_id in bound)
        filters = [(_("Branches"), ", ".join(departments.mapped('name'))
                    or _("All branches you may see"))]
        if people:
            filters.append((_("Employees"), ", ".join(people.mapped('name')) if len(people) <= 3
                            else _("%(count)s employees", count=len(people))))
        return filters

    def _group_rows(self, rows, sum_keys=()):
        """Rows (each with a '_branch' department) into one group per branch, with a subtotal of
        `sum_keys` per branch and for the whole sheet; groups and rows in name order."""
        groups, branch_of = {}, {}
        for row in rows:
            department = row.pop('_branch')
            # Once per department: _branch_of looks the root up again on every call.
            if department.id not in branch_of:
                branch_of[department.id] = self._branch_of(department)
            branch = branch_of[department.id]
            groups.setdefault(branch.id, {'name': branch.name or _("No branch"), 'rows': []})
            groups[branch.id]['rows'].append(row)
        ordered = sorted(groups.values(), key=lambda group: group['name'])
        for group in ordered:
            group['rows'].sort(key=lambda row: row.get('name') or '')
            group['subtotal'] = {key: sum(row.get(key) or 0 for row in group['rows'])
                                 for key in sum_keys} if sum_keys else None
        totals = {key: sum(group['subtotal'][key] for group in ordered)
                  for key in sum_keys} if sum_keys and ordered else None
        return ordered, totals

    def _sheet(self):
        """The dict the shared template lays out. Each report overrides it."""
        raise NotImplementedError

    def _sheet_values(self):
        self.ensure_one()
        self._check_source()
        sheet = {
            'title': self._report_title, 'department_line': _("Human Resources"),
            'filters': [], 'cards': [], 'caption': None, 'caption_sub': None, 'columns': [],
            'groups': [], 'totals': None, 'empty': _("Nothing to report for this period."), 'notes': [],
            'signatures': [_("Prepared by"), _("HR Manager"), _("General Manager")],
        }
        sheet.update(self._sheet())
        cards = sheet['cards']
        sheet.update({'printed_on': fields.Date.context_today(self), 'ink': self.ink,
                      'prepared_by': self.env.user.name,
                      'currency': self.env.company.currency_id,
                      'card_rows': [cards[i:i + CARDS_A_ROW] for i in range(0, len(cards), CARDS_A_ROW)]})
        return sheet

    # ------------------------------------------------------------------ buttons

    def action_print(self):
        self.ensure_one()
        self._check_source()
        if self.output_format == 'xlsx':
            return self._retail_xlsx_download()
        if self.output_format == 'docx':
            return self._retail_docx_download()
        # config=False: an administrator whose company has no document layout chosen would get
        # the layout wizard instead of the report; this sheet never uses that layout.
        return self.env.ref(self._report_xmlid).report_action(self, config=False)

    def action_preview(self):
        self.ensure_one()
        self._check_source()
        # Excel has no preview: what is asked for is the file.
        if self.output_format == 'xlsx':
            return self._retail_xlsx_download()
        if self.output_format == 'docx':
            return self._retail_docx_download()
        action = self.env.ref(self._report_xmlid).report_action(self, config=False)
        action['report_type'] = 'qweb-html'
        return action

    def action_excel(self):
        """The same sheet as an Excel file: title, filters, cards and table as printed, with the
        figures written as numbers a spreadsheet can add up rather than as text."""
        self.ensure_one()
        sheet = self._sheet_values()
        out = io.BytesIO()
        # Text stays text: by default xlsxwriter turns a string starting with "=" into a live formula
        # and an address into a link, and names here come from outside Odoo (True5's stores and
        # units) as well as from people.
        book = xlsxwriter.Workbook(out, {'in_memory': True, 'strings_to_formulas': False,
                                         'strings_to_urls': False})
        # Excel refuses a sheet name over 31 characters or with any of []:*?/\ in it.
        name = re.sub(r'[\[\]:*?/\\]', ' ', sheet['title'] or '').strip()[:31].strip()
        page = book.add_worksheet(name or 'Report')
        lang = self.env['res.lang']._lang_get(self.env.lang or 'en_US')
        if lang and lang.direction == 'rtl':
            page.right_to_left()
        bold = book.add_format({'bold': True})
        title = book.add_format({'bold': True, 'font_size': 14})
        head = book.add_format({'bold': True, 'bg_color': '#394152', 'font_color': '#ffffff', 'border': 1})
        group = book.add_format({'bold': True, 'bg_color': '#eef3e6'})
        number_formats = (
            ('number', '#,##0.##'), ('money', '#,##0.00'), ('amount', '#,##0'), ('decimal', '#,##0.00'),
            ('percent', '0.0#"%"'), ('delta', '+0.0"%";-0.0"%";0"%"'))
        numeric = {kind for kind, _fmt in number_formats}
        # The row colours of the printed sheet (a sub that says "red: nothing left" means them).
        tone_colours = {'bad': '#b3261e', 'warn': '#9a6a00', 'good': '#1e7b45'}
        formats = {(kind, tone): book.add_format({'num_format': fmt, 'font_color': colour} if colour
                                                 else {'num_format': fmt})
                   for kind, fmt in number_formats + (('text', '@'),)
                   for tone, colour in ((None, None), *tone_colours.items())}
        row = 0
        page.write_string(row, 0, str(sheet['title'] or ''), title)
        row += 1
        for label, value in sheet['filters']:
            page.write_string(row, 0, str(label), bold)
            page.write_string(row, 1, str(value))
            row += 1
        for card in sheet['cards']:
            page.write_string(row, 0, str(card['label']), bold)
            number = card.get('number', card['value'])
            kind = card.get('number_kind') or ('money' if card.get('kind') == 'money' else 'number')
            if isinstance(number, (int, float)) and not isinstance(number, bool):
                page.write_number(row, 1, number, formats[kind, None])
            else:
                page.write_string(row, 1, str(card['value']))
            for col, extra in ((2, card.get('delta')), (3, card.get('sub'))):
                if extra:
                    page.write_string(row, col, str(extra))
            row += 1
        row += 1
        if sheet.get('caption'):
            page.write_string(row, 0, str(sheet['caption']), bold)
            if sheet.get('caption_sub'):
                page.write_string(row, 1, str(sheet['caption_sub']))
            row += 1
        columns = sheet['columns']
        for col, column in enumerate(columns):
            page.write_string(row, col, str(column['label']), head)
            page.set_column(col, col, 18 if column['kind'] == 'text' else 13)
        for block in sheet['groups']:
            if block['name'] and block['rows']:
                row += 1
                page.write_string(row, 0, str(block['name']), group)
            for line in block['rows']:
                row += 1
                tone = line.get('_tone') if line.get('_tone') in tone_colours else None
                for col, column in enumerate(columns):
                    value = line.get(column['key'])
                    if isinstance(value, (int, float)) and column['kind'] in numeric:
                        page.write_number(row, col, value, formats[column['kind'], tone])
                    elif value not in (None, False):
                        page.write_string(row, col, str(value), formats['text', tone])
        for note in sheet['notes']:
            row += 2
            page.write_string(row, 0, str(note))
        book.close()
        attachment = self.env['ir.attachment'].create({
            'name': f"{self._retail_file_stem(sheet)}.xlsx", 'datas': base64.b64encode(out.getvalue()),
            'res_model': self._name, 'res_id': self.id,
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        })
        return {'type': 'ir.actions.act_url', 'url': f'/web/content/{attachment.id}?download=true',
                'target': 'self'}

    def _retail_file_stem(self, sheet):
        """The name a downloaded file carries, without its extension."""
        return "%s %s - %s" % (sheet['title'], self.date_from, self.date_to)

    def _retail_xlsx_download(self):
        """The same sheet as an Excel workbook, handed to the browser as a download."""
        sheet = self._sheet_values()
        return xlsx_download(self, sheet, "%s.xlsx" % self._retail_file_stem(sheet))

    def _retail_docx_download(self):
        """The same sheet as a Word document on the letterhead, handed to the browser."""
        sheet = self._sheet_values()
        return sheet_docx_download(self, sheet, "%s.docx" % self._retail_file_stem(sheet))


class RetailReportParser(models.AbstractModel):
    """The report values of every wizard of the app: one sheet per wizard record. Each report's
    own `report.retail_reports.<template>` inherits this and names its wizard."""
    _name = 'retail.report.parser'
    _description = "Report Values (shared)"

    _wizard_model = None

    @api.model
    def _check_report_groups(self):
        """A report action's groups only filter the Print menu; /report/pdf/... renders whatever
        it is given. The pay reports name who may print them, so that holds here too."""
        report = self.env['ir.actions.report']._get_report_from_name(
            self._name.removeprefix('report.'))
        if self.env.su or not report.group_ids:
            return
        # The groups the user is treated as holding: the view-only role is lent them, not given them.
        if not set(report.group_ids.ids) & set(self.env.user._get_group_ids()):
            raise AccessError(_("You may not print this report."))

    @api.model
    def _get_report_values(self, docids, data=None):
        self._check_report_groups()
        wizards = self.env[self._wizard_model].browse(docids)
        return {
            'doc_ids': wizards.ids, 'doc_model': self._wizard_model, 'docs': wizards,
            'sheets': {wizard.id: wizard._sheet_values() for wizard in wizards},
        }
