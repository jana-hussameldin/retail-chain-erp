"""The date of birth and the sex an Egyptian national ID already says.

The fourteen digits are: the century (2 for the 1900s, 3 for the 2000s), the date of birth as
YYMMDD, the governorate of birth, a sequence whose last digit is odd for a man and even for a
woman, and a check digit. HR typed the same facts a second time, and a typo there -- a birthday
one digit off -- moves the annual leave a person is due at fifty without anybody noticing.

Only an empty field is filled: what HR entered stays, even where it disagrees, because the person
in front of them may know better than the card a clerk misread.
"""
import re
from datetime import date

from odoo import api, fields, models

NATIONAL_ID_DIGITS = re.compile(r'^\d{14}$')
CENTURIES = {'2': 1900, '3': 2000}
# The governorates of birth by the codes the Civil Status Organization issues; 88 is abroad.
GOVERNORATE_NAMES = {
    '01': "القاهرة", '02': "الإسكندرية", '03': "بورسعيد", '04': "السويس", '11': "دمياط",
    '12': "الدقهلية", '13': "الشرقية", '14': "القليوبية", '15': "كفر الشيخ", '16': "الغربية",
    '17': "المنوفية", '18': "البحيرة", '19': "الإسماعيلية", '21': "الجيزة", '22': "بني سويف",
    '23': "الفيوم", '24': "المنيا", '25': "أسيوط", '26': "سوهاج", '27': "قنا", '28': "أسوان",
    '29': "الأقصر", '31': "البحر الأحمر", '32': "الوادي الجديد", '33': "مطروح",
    '34': "شمال سيناء", '35': "جنوب سيناء", '88': "خارج مصر",
}
GOVERNORATE_CODES = set(GOVERNORATE_NAMES)


def national_id_facts(value, today=None):
    """(date of birth, 'male' or 'female') read from an Egyptian national ID, or (None, None)
    when the value is not one -- wrong length, an unknown century or governorate, a date that
    does not exist or has not happened yet."""
    digits = (value or '').strip()
    if not NATIONAL_ID_DIGITS.match(digits):
        return None, None
    century = CENTURIES.get(digits[0])
    if not century or digits[7:9] not in GOVERNORATE_CODES:
        return None, None
    try:
        born = date(century + int(digits[1:3]), int(digits[3:5]), int(digits[5:7]))
    except ValueError:
        return None, None
    if born > (today or date.today()):
        return None, None
    return born, ('male' if int(digits[12]) % 2 else 'female')


class HrEmployeeNationalIdFacts(models.Model):
    _inherit = 'hr.employee'

    @api.onchange('identification_id')
    def _onchange_retail_national_id_facts(self):
        born, sex = national_id_facts(self.identification_id)
        if born and not self.birthday:
            self.birthday = born
        if sex and not self.sex:
            self.sex = sex

    @api.model_create_multi
    def create(self, vals_list):
        employees = super().create(vals_list)
        employees._retail_fill_from_national_id()
        return employees

    def write(self, vals):
        result = super().write(vals)
        if 'identification_id' in vals:
            self._retail_fill_from_national_id()
        return result

    def _retail_fill_from_national_id(self):
        """Fill the empty date of birth and sex from the national ID. Also run on an upgrade of
        this module, for the people already on file."""
        today = fields.Date.context_today(self)
        for employee in self.sudo():
            if employee.is_foreign_worker:
                continue
            born, sex = national_id_facts(employee.identification_id, today)
            values = {}
            if born and not employee.birthday:
                values['birthday'] = born
            if sex and not employee.sex:
                values['sex'] = sex
            if values:
                employee.write(values)

    @api.model
    def _retail_fill_all_from_national_id(self):
        self.with_context(active_test=False).sudo().search([
            ('identification_id', '!=', False),
            '|', ('birthday', '=', False), ('sex', '=', False),
        ])._retail_fill_from_national_id()
