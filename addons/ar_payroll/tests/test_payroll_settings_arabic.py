"""The payroll settings page reads Arabic in Arabic: OCA leaves these
terms untranslated, so this module carries them."""
from lxml import etree

from odoo.tests import TransactionCase, tagged

ENGLISH = [
    "Post payslips in accounting",
    "Calculation Settings",
    "Leaves with positive values",
    "In payslip worked days, leave days/hours have positive values",
    "Allow canceling confirmed payslips",
    "Allow users to cancel confirmed payslips",
    "Confirm payslips without recomputing",
    "Prevent payslips from being recomputed when confirming them",
    "Allow editing payslip lines",
    "Allow users to edit some payslip line fields manually",
    "Require code/category on rules, categories and structures",
    "Require rule.code, rule.category, category.code, structure.code",
]


@tagged('post_install', '-at_install')
class TestPayrollSettingsArabic(TransactionCase):

    def _texts(self, lang):
        view = self.env.ref('base.res_config_settings_view_form')
        arch = self.env['res.config.settings'].with_context(lang=lang).get_view(
            view.id, 'form')['arch']
        app = etree.fromstring(arch).find(".//app[@name='payroll']")
        texts = set()
        for node in app.iter():
            texts.update(node.get(attr) for attr in ('string', 'help', 'title') if node.get(attr))
        return texts

    def test_english_is_unchanged(self):
        texts = self._texts('en_US')
        for term in ENGLISH:
            self.assertIn(term, texts)

    def test_no_english_left_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.env['ir.module.module']._load_module_terms(['payroll', 'ar_payroll'], ['ar_001'])
        texts = self._texts('ar_001')
        for term in ENGLISH:
            self.assertNotIn(term, texts)
        self.assertIn("إعدادات الحساب", texts)
        self.assertIn("السماح بإلغاء إيصالات المرتب المؤكدة", texts)
