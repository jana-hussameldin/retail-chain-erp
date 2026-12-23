"""The "Reporting" menu under Employees holds only the skills reports, so it was renamed to say so
; Learning's entries joined it, and the name says both."""
from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestReportingMenuRenamed(RetailHrCase):

    def test_the_menu_is_named_skills_and_training(self):
        menu = self.env.ref('hr.hr_menu_hr_reports')

        self.assertEqual(menu.name, "Skills and Training")

    def test_it_holds_the_skills_reports_and_learnings_entries_only(self):
        menu = self.env.ref('hr.hr_menu_hr_reports')
        expected = self.env['ir.ui.menu']
        for xmlid in ('hr_skills.hr_employee_skill_report_menu', 'hr_skills.hr_certification_menu',
                      'hr_skills.menu_learnings_training_attendances'):
            expected |= self.env.ref(xmlid)

        self.assertEqual(menu.child_id, expected)
