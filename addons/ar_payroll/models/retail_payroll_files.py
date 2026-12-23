"""The month's files for Social Insurance and the Tax Authority.

Every figure was already on the payslip; what was missing was the file each of them takes. Two
workbooks, from confirmed payslips only -- a file sent out is a return filed, and a
draft can still change. No bank file: the owner does not want one.

- SOCIAL INSURANCE: the insured, on the wage they are registered on, with the employee's and the
  company's shares (Law 148/2019) as the payslip took them.
- SALARY TAX: the taxable pay and the tax per person (Law 7/2024), the figures the monthly
  return asks for. The company bears the tax, and the sheet says so. The
  Authority's own upload template replaces COLUMNS_TAX once the accountant shares it.

Arabic only and written straight, like the payroll sheet: these are files for Egyptian bodies.
HR, Finance and the General Manager, as the payroll sheet (rule 10: never a branch).
"""
import base64
import io

import xlsxwriter

from odoo import _, models
from odoo.exceptions import UserError

COLUMNS_INSURANCE = [
    ('seq', "م", 'int'), ('code', "الكود", 'text'), ('name', "اسم الموظف", 'text'),
    ('national_id', "الرقم القومي", 'text'), ('branch', "الفرع", 'text'),
    ('wage', "أجر الاشتراك", 'money'), ('employee', "حصة العامل ١١٪", 'money'),
    ('employer', "حصة صاحب العمل ١٨٫٧٥٪", 'money'), ('total', "الإجمالي", 'money'),
]
COLUMNS_TAX = [
    ('seq', "م", 'int'), ('code', "الكود", 'text'), ('name', "اسم الموظف", 'text'),
    ('national_id', "الرقم القومي", 'text'), ('gross', "إجمالي الاستحقاقات", 'money'),
    ('insurance', "التأمينات (حصة العامل)", 'money'), ('taxable', "الوعاء الخاضع", 'money'),
    ('tax', "الضريبة المستحقة", 'money'),
]
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
ARABIC_DIGITS = str.maketrans('0123456789.', '٠١٢٣٤٥٦٧٨٩٫')


def _arabic_percent(rate):
    """11.0 -> ١١٪, 18.75 -> ١٨٫٧٥٪: the way the headers have always written the rates."""
    return ('%g' % rate).translate(ARABIC_DIGITS) + '٪'


class RetailPayrollFiles(models.TransientModel):
    _inherit = 'retail.salary.charge.report'

    def _payroll_file_slips(self):
        self.ensure_one()
        if not self._may_read_pay():
            raise UserError(_("The payroll sheet is for HR, Finance and the General Manager."))
        slips = self.env['hr.payslip'].sudo().search(self._payslip_domain(), order='id')
        if not slips:
            raise UserError(_("There is no confirmed payslip in this period: the files are made "
                              "from confirmed payslips only."))
        return slips.sorted(lambda slip: slip.employee_id.name or '')

    @staticmethod
    def _payroll_file_lines(slip):
        lines = {}
        for line in slip.line_ids:
            lines[line.code] = lines.get(line.code, 0.0) + line.total
        return lines

    def _payroll_file_person(self, seq, slip):
        employee = slip.employee_id
        # The payslips are read in sudo; the national ID still goes only to whoever may read it
        # on the employee (the operations manager reads pay, not identity documents).
        Employee = self.env['hr.employee']
        shows_id = Employee._has_field_access(Employee._fields['identification_id'], 'read')
        return {'seq': seq, 'code': employee.employee_code or '', 'name': employee.name,
                'national_id': (employee.identification_id or '') if shows_id else ''}

    # ------------------------------------------------------------------ the three files

    def _insurance_file_rows(self):
        rows = []
        for slip in self._payroll_file_slips():
            if not slip.retail_insured:
                continue
            row = self._payroll_file_person(len(rows) + 1, slip)
            employee_share = slip.retail_insurance_employee or 0.0
            employer_share = slip.retail_insurance_employer or 0.0
            row.update({
                'branch': self._branch_of(
                    slip.employee_id._retail_filed_department_on(slip.date_to)).name or '',
                # The contribution wage: the registered one kept inside the settings' bounds, the
                # figure the shares beside it were taken on. The raw one did not match them.
                'wage': slip.retail_insurance_base or 0.0,
                'employee': employee_share, 'employer': employer_share,
                'total': round(employee_share + employer_share, 2),
            })
            rows.append(row)
        return rows

    def _tax_file_rows(self):
        rows = []
        for slip in self._payroll_file_slips():
            lines = self._payroll_file_lines(slip)
            row = self._payroll_file_person(len(rows) + 1, slip)
            row.update({
                'gross': lines.get('GROSS', 0.0),
                'insurance': slip.retail_insurance_employee or 0.0,
                'taxable': slip.retail_taxable_amount or 0.0,
                'tax': slip.retail_income_tax or 0.0,
            })
            rows.append(row)
        return rows

    # ------------------------------------------------------------------ the workbook

    def _payroll_file_workbook(self, title, sheets):
        """sheets: [(sheet name, heading, columns, rows)]. Totals under every money column."""
        output = io.BytesIO()
        book = xlsxwriter.Workbook(output, {'in_memory': True})
        heading_fmt = book.add_format({'bold': True, 'font_size': 14, 'align': 'center'})
        head = book.add_format({'bold': True, 'bg_color': '#D9E1F2', 'border': 1,
                                'text_wrap': True, 'align': 'center', 'valign': 'vcenter'})
        fmt = {'text': book.add_format({'border': 1, 'num_format': '@'}),
               'int': book.add_format({'border': 1}),
               'money': book.add_format({'border': 1, 'num_format': '#,##0.00'})}
        total_fmt = book.add_format({'bold': True, 'border': 1, 'num_format': '#,##0.00',
                                     'bg_color': '#F2F2F2'})
        for name, heading, columns, rows in sheets:
            sheet = book.add_worksheet(name)
            sheet.right_to_left()
            sheet.merge_range(0, 0, 0, len(columns) - 1, heading, heading_fmt)
            for col, (key, label, kind) in enumerate(columns):
                sheet.write(2, col, label, head)
                sheet.set_column(col, col, 6 if kind == 'int' else 28 if key == 'name' else 18)
            sheet.set_row(2, 32)
            sheet.freeze_panes(3, 0)
            r = 3
            for row in rows:
                for col, (key, _label, kind) in enumerate(columns):
                    value = row.get(key)
                    if kind == 'text':
                        # As text: a national ID or an account number written as a number loses
                        # its leading zeros and its last digits to Excel's float.
                        sheet.write_string(r, col, str(value or ''), fmt[kind])
                    else:
                        sheet.write_number(r, col, value or 0, fmt[kind])
                r += 1
            if rows:
                sheet.write(r, 2, "الإجمالي (%s)" % len(rows), total_fmt)
                for col, (key, _label, kind) in enumerate(columns):
                    if kind == 'money':
                        sheet.write_number(r, col, round(sum(row[key] for row in rows), 2),
                                           total_fmt)
        book.close()
        name = "%s %s - %s.xlsx" % (title, self.date_from, self.date_to)
        attachment = self.env['ir.attachment'].create({
            'name': name, 'datas': base64.b64encode(output.getvalue()), 'mimetype': XLSX,
            'res_model': self._name, 'res_id': self.id})
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': '/web/content/%s?download=true' % attachment.id}

    def _payroll_file_period(self):
        return "من %s إلى %s" % (self.date_from, self.date_to)

    def _insurance_file_columns(self):
        """COLUMNS_INSURANCE with the shares headed by the rates the payslips were computed on,
        HR's settings when they do not all agree: the rates are settings, not the law's 11% and
        18.75% for ever."""
        rates = self.env['retail.payroll.law']._insurance_settings()
        seen = {'employee_rate': set(), 'employer_rate': set()}
        for slip in self._payroll_file_slips():
            for key, rate in (slip._retail_insurance_rates() or {}).items():
                if rate:    # an excluded employee share reads as 0%, not as the rate
                    seen[key].add(rate)
        rates.update({key: values.pop() for key, values in seen.items() if len(values) == 1})
        labels = {'employee': "حصة العامل %s" % _arabic_percent(rates['employee_rate']),
                  'employer': "حصة صاحب العمل %s" % _arabic_percent(rates['employer_rate'])}
        return [(key, labels.get(key, label), kind) for key, label, kind in COLUMNS_INSURANCE]

    def action_insurance_file_xlsx(self):
        self.ensure_one()
        return self._payroll_file_workbook("التأمينات", [(
            "التأمينات", "اشتراكات التأمينات الاجتماعية %s — قانون ١٤٨ لسنة ٢٠١٩"
            % self._payroll_file_period(), self._insurance_file_columns(),
            self._insurance_file_rows())])

    def action_tax_file_xlsx(self):
        self.ensure_one()
        return self._payroll_file_workbook('ضريبة الرواتب', [(
            "الضريبة", "ضريبة كسب العمل %s — قانون ٧ لسنة ٢٠٢٤، والضريبة تتحملها الشركة"
            % self._payroll_file_period(), COLUMNS_TAX, self._tax_file_rows())])
