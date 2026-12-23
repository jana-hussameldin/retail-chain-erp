"""Odoo's own Arabic that read wrong on our screens, corrected where the web client gets it."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCoreWebTerms(TransactionCase):

    def _web(self, lang, module='web'):
        translations, _params = self.env['ir.http']._get_translations_for_webclient([module], lang)
        return {message['id']: message['string'] for message in translations[module]['messages']}

    def test_the_apps_grid_is_wholly_in_arabic(self):
        terms = self._web('ar_001', 'web_responsive')
        self.assertEqual(terms['Nothing to show'], "لا توجد نتائج")
        self.assertIn('Search menus...', terms)

    def test_the_list_row_button_opens_not_names_a_model(self):
        """Each row of "absences to classify" ended in "أداة العرض"."""
        terms = self._web('ar_001')
        self.assertEqual(terms['View'], "فتح")
        self.assertNotIn("أداة العرض", terms.values())

    def test_the_rest_of_odoos_arabic_is_left_alone(self):
        terms = self._web('ar_001')
        self.assertEqual(terms['Save'], "حفظ")
        self.assertGreater(len(terms), 1000)

    def test_another_language_is_untouched(self):
        translations, _params = self.env['ir.http']._get_translations_for_webclient(['web'], 'fr_FR')
        terms = {message['id']: message['string'] for message in translations['web']['messages']}
        self.assertNotEqual(terms.get('View'), "فتح")
