"""Where the leave screens are reached from."""
from datetime import date

from odoo.modules.module import get_manifest
from odoo.tests import tagged

from odoo.addons import ar_leave

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestLeaveMenus(RetailLeaveCase):

    def _user(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref(group).id])]})

    def test_an_hr_officer_reaches_the_unused_leave_and_has_it_as_a_task(self):
        """It sat under Time Off > Management, which only Time Off officers open."""
        hr = self._user('hr.group_hr_user', 'menus.hr')
        visible = self.env['ir.ui.menu'].with_user(hr)._visible_menu_ids()
        self.assertIn(self.env.ref('ar_leave.menu_leave_carryover').id, visible)

        employee = self._employee("Carryover Person")
        self.env['retail.leave.carryover'].sudo().create({
            'employee_id': employee.id, 'year_start': date(2025, 1, 1),
            'year_end': date(2025, 12, 31), 'next_year_start': date(2026, 1, 1), 'days': 4})
        tasks = self.env['retail.task.board'].with_user(hr)._retail_tasks()
        task = next(task for task in tasks if task and task['key'] == 'leave_carryover')
        self.assertGreaterEqual(task['count'], 1)

    def test_no_screen_draws_made_up_leave_when_empty(self):
        """an empty Time Off screen showed Odoo's sample requests under English
        names, faded, and they read as real people's leave."""
        for model, view_type in (('hr.leave', 'kanban'), ('hr.leave', 'list'), ('hr.leave', 'graph'),
                                 ('hr.leave', 'pivot'), ('hr.leave.allocation', 'list'),
                                 ('hr.leave.allocation', 'kanban'), ('hr.leave.accrual.plan', 'list'),
                                 ('hr.leave.report', 'graph'), ('hr.leave.report', 'pivot'),
                                 ('hr.leave.employee.type.report', 'pivot')):
            with self.subTest(model=model, view=view_type):
                arch = self.env[model].get_view(view_type=view_type)['arch']
                self.assertNotIn('sample="1"', arch)
        for xmlid in ('hr_holidays.hr_leave_view_kanban', 'hr_holidays.view_holiday_list',
                      'hr_holidays.view_evaluation_report_graph', 'hr_holidays.view_holiday_pivot'):
            view = self.env.ref(xmlid)
            arch = self.env[view.model].get_view(view.id)['arch']
            self.assertNotIn('sample="1"', arch, xmlid)

    def test_switching_time_off_off_hides_its_menu_again(self):
        """Review (L-06): hooks.uninstall_hook was written but never named in the
        manifest, so Odoo never ran it and the Time Off menu stayed after an uninstall."""
        manifest = get_manifest('ar_leave')
        self.assertEqual(manifest.get('uninstall_hook'), 'uninstall_hook')
        self.assertTrue(callable(getattr(ar_leave, manifest['uninstall_hook'], None)))
