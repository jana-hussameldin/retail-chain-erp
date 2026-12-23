"""Work regulation clauses 3, 9, 25 and 27: hiring documents within 30 days (an alert
only, the owner's decision), three months' probation, a resignation with 15 days' notice at least
and its reason, settled on the 10th, and custody cleared with the HR manager."""
from datetime import date
from itertools import count
from unittest.mock import patch

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestEmploymentPolicy(TransactionCase):

    def setUp(self):
        super().setUp()
        n = next(_SERIAL)
        self.employee = self.env['hr.employee'].create({
            'name': "Policy Hire %s" % n, 'private_phone': '01012345678',
            'identification_id': '29601019%06d' % n, 'hire_date': date(2026, 8, 1)})
        # English named: a user without a language is written to in Arabic wherever Arabic is installed.
        self.hr_manager = self.env['res.users'].create({
            'name': "Policy HR Manager", 'login': "policy.hrm.%s" % n, 'lang': 'en_US',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_manager').id])]})

    def test_documents_are_due_30_days_and_probation_3_months_after_hiring(self):
        self.assertEqual(self.employee.retail_documents_due, date(2026, 8, 31))
        self.assertEqual(self.employee.retail_probation_end, date(2026, 11, 1))

    def test_overdue_documents_raise_a_task_once_and_touch_no_pay(self):
        # Hired after the regulation took effect: the alert is for those hired under it.
        self.employee.hire_date = date(2026, 10, 1)
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 11, 5)):
            self.env['hr.employee']._cron_retail_employment_alerts()
            self.env['hr.employee']._cron_retail_employment_alerts()
        tasks = self.employee.activity_ids.filtered(lambda a: 'clause 3' in (a.summary or ''))
        self.assertEqual(len(tasks.filtered(lambda a: a.user_id == self.hr_manager)), 1)
        self.employee.retail_documents_complete = True
        self.assertFalse(self.env['hr.employee'].search([
            ('id', '=', self.employee.id), ('retail_documents_complete', '=', False)]))

    def _contract_tasks(self):
        return self.employee.activity_ids.filtered(lambda a: 'Contract ends' in (a.summary or ''))

    def test_a_contract_ending_is_told_to_hr_a_month_then_a_week_ahead(self):
        self.employee.version_id.sudo().write({'contract_date_start': date(2025, 12, 1),
                                               'contract_date_end': date(2026, 11, 30)})
        Employee = self.env['hr.employee']
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 10, 20)):
            Employee._cron_retail_employment_alerts()
        self.assertFalse(self._contract_tasks(), "more than a month ahead")
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 11, 1)):
            Employee._cron_retail_employment_alerts()
            Employee._cron_retail_employment_alerts()
        tasks = self._contract_tasks()
        self.assertEqual(len(tasks.filtered(lambda a: a.user_id == self.hr_manager)), 1)
        self.assertEqual(tasks[:1].date_deadline, date(2026, 11, 30))
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 11, 24)):
            Employee._cron_retail_employment_alerts()
            Employee._cron_retail_employment_alerts()
        self.assertEqual(len(self._contract_tasks().filtered(
            lambda a: a.user_id == self.hr_manager)), 2)

    def test_the_branch_manager_is_not_told_of_a_contract_ending(self):
        manager_user = self.env['res.users'].create({
            'name': "Policy Branch", 'login': "policy.bm.%s" % next(_SERIAL), 'lang': 'en_US',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        branch = self.env['hr.department'].create({'name': "Policy Branch Dept"})
        manager = self.env['hr.employee'].create({
            'name': "Policy Branch Manager", 'private_phone': '01012345678',
            'identification_id': '29601019%06d' % (500000 + next(_SERIAL)),
            'user_id': manager_user.id})
        branch.manager_id = manager
        self.employee.department_id = branch
        self.employee.version_id.sudo().write({'contract_date_start': date(2025, 12, 1),
                                               'contract_date_end': date(2026, 11, 30)})
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 11, 1)):
            self.env['hr.employee']._cron_retail_employment_alerts()
        self.assertTrue(self._contract_tasks())
        self.assertFalse(self._contract_tasks().filtered(lambda a: a.user_id == manager_user))

    def test_hiring_and_probation_alerts_reach_hr_alone(self):
        """The branch has no account, and the hire date, the documents due and the probation end
        are HR's fields: neither the branch's manager nor the section's is told."""
        branch = self.env['hr.department'].create({
            'name': "Policy Dated Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        section = self.env['hr.department'].create({'name': "Policy Tills",
                                                    'parent_id': branch.id})
        outsiders = self.env['res.users']
        for department in (branch, section):
            serial = next(_SERIAL)
            user = self.env['res.users'].create({
                'name': "Policy Head", 'login': "policy.head.%s" % serial,
                'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
            department.manager_id = self.env['hr.employee'].create({
                'name': "Policy Head", 'private_phone': '01012345678', 'user_id': user.id,
                'identification_id': '29601019%06d' % (600000 + serial),
                'department_id': department.id})
            outsiders |= user
        self.employee.write({'department_id': section.id, 'hire_date': date(2026, 10, 1)})

        for today in (date(2026, 11, 5), date(2026, 12, 28)):
            with patch('odoo.fields.Date.context_today', return_value=today):
                self.env['hr.employee']._cron_retail_employment_alerts()

        tasks = self.employee.activity_ids
        self.assertFalse(tasks.filtered(lambda a: a.user_id in outsiders))
        hr_notes = ' '.join(str(a.note) for a in tasks if a.user_id == self.hr_manager)
        for day in ('2026-10-01', '2026-10-31', '2027-01-01'):
            self.assertIn(day, hr_notes)

    def _resignation(self, **values):
        return self.env['retail.resignation'].create({
            'employee_id': self.employee.id, 'submitted_on': date(2026, 9, 1),
            'last_working_day': date(2026, 9, 30), 'reason': "Moving to another city.",
            **values})

    def test_a_resignation_needs_15_days_notice(self):
        with self.assertRaises(ValidationError):
            self._resignation(last_working_day=date(2026, 9, 10))

    def test_the_settlement_is_on_the_10th_after_the_financial_month(self):
        """left between the 21st and the 20th, paid on the 10th after."""
        self.assertEqual(self._resignation().settlement_date, date(2026, 11, 10))
        self.assertEqual(self._resignation(last_working_day=date(2026, 9, 16)).settlement_date,
                         date(2026, 10, 10))
        self.assertEqual(self._resignation(last_working_day=date(2026, 9, 20)).settlement_date,
                         date(2026, 10, 10))
        self.assertEqual(self._resignation(last_working_day=date(2026, 9, 21)).settlement_date,
                         date(2026, 11, 10))

    def test_custody_is_cleared_before_closing(self):
        record = self._resignation(custody_ids=[(0, 0, {'name': "Till key"})])
        record.action_submit()
        record.action_accept()
        with self.assertRaises(UserError):
            record.with_user(self.hr_manager).action_clear()
        record.custody_ids.returned = True
        record.with_user(self.hr_manager).action_clear()
        self.assertEqual(record.state, 'cleared')
        self.assertEqual(self.employee.departure_date, date(2026, 9, 30))

    # ------------------------------------------------------------ contract types

    def test_a_new_employee_starts_on_probation_and_turns_annual_after_three_months(self):
        probation = self.env.ref('ar_hr.contract_type_probation')
        annual = self.env.ref('ar_hr.contract_type_annual')
        self.assertEqual(self.employee.version_id.contract_type_id, probation)
        Version = self.env['hr.version']
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 10, 31)):
            Version._cron_retail_end_probation()
        self.assertEqual(self.employee.version_id.contract_type_id, probation, "not three months")
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 11, 1)):
            Version._cron_retail_end_probation()
        self.assertEqual(self.employee.version_id.contract_type_id, annual)

    def test_a_type_chosen_by_hand_is_kept(self):
        part_time = self.env.ref('ar_hr.contract_type_part_time')
        self.employee.version_id.contract_type_id = part_time
        with patch('odoo.fields.Date.context_today', return_value=date(2027, 1, 1)):
            self.env['hr.version']._cron_retail_end_probation()
        self.assertEqual(self.employee.version_id.contract_type_id, part_time)

    def test_the_reminder_is_written_in_its_readers_language(self):
        """the job runs with no language, and the to-dos were English on the
        Arabic screens."""
        self.env['res.lang']._activate_lang('ar_001')
        self.hr_manager.lang = 'ar_001'
        self.employee.hire_date = date(2026, 10, 1)
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 11, 5)):
            self.env['hr.employee']._cron_retail_employment_alerts()
        mine = self.employee.activity_ids.filtered(lambda a: a.user_id == self.hr_manager)
        self.assertEqual(mine.mapped('summary'), ["مسوغات التعيين متأخرة (بند 3)"])

    def test_a_first_contract_with_no_start_begins_on_the_hire_date(self):
        """about people whose hire date was there."""
        self.employee.version_id.contract_date_start = False
        self.employee.hire_date = date(2026, 8, 3)
        self.assertEqual(self.employee.contract_date_start, date(2026, 8, 3))

        self.employee.version_id.contract_date_start = date(2026, 9, 1)
        self.employee.hire_date = date(2026, 8, 4)
        self.assertEqual(self.employee.contract_date_start, date(2026, 9, 1),
                         "a start somebody entered is theirs")
