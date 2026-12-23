"""Sick and maternity leave are HR's to decide, not the person's leave manager's."""
from datetime import date

from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo.addons.mail.tools.discuss import Store

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestMedicalLeaveToHr(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department("Medical Office")
        self.employee = self._employee("Medical Person", department_id=self.branch.id)
        self.employee.sudo().write({'hire_date': date(2020, 1, 1), 'sex': 'female'})
        self.manager = self.env['res.users'].create({
            'name': 'medical.leader', 'login': 'medical.leader',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ar_hr.group_team_leader').id])]})
        self.hr = self.env['res.users'].create({
            'name': 'medical.hr', 'login': 'medical.hr',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])]})
        self.employee.sudo().leave_manager_id = self.manager

    def _leave(self, xmlid, day='2026-11-02'):
        return self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id, 'holiday_status_id': self.env.ref(xmlid).id,
            'request_date_from': day, 'request_date_to': day})

    def test_the_leave_manager_cannot_approve_sick_leave_and_hr_can(self):
        for xmlid, day in (('ar_leave.leave_type_sick', '2026-11-02'),
                           ('ar_leave.leave_type_maternity', '2026-11-09')):
            with self.subTest(leave=xmlid):
                leave = self._leave(xmlid, day)
                self.assertNotIn('validate', leave.with_user(self.manager)
                                 ._get_next_states_by_state()['confirm'])
                self.assertIn('validate', leave.with_user(self.hr)
                              ._get_next_states_by_state()['confirm'])
                self.assertIn(self.hr, leave._get_responsible_for_approval())

    def test_annual_leave_stays_with_the_leave_manager(self):
        leave = self._leave('ar_leave.leave_type_annual')
        self.assertIn('validate', leave.with_user(self.manager)
                      ._get_next_states_by_state()['confirm'])

    def _user(self, login, *groups):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id]
                           + [self.env.ref(group).id for group in groups])]})

    def test_only_hr_reads_the_medical_certificate(self):
        """the certificate is HR's alone. The leave manager, Finance and
        Operations still read the leave itself -- its type, dates and state."""
        leave = self._leave('ar_leave.leave_type_sick')
        Attachment = self.env['ir.attachment']
        certificate = Attachment.create({'name': 'certificate.pdf', 'datas': 'bm90ZQ==',
                                         'res_model': 'hr.leave', 'res_id': leave.id})
        posted = Attachment.create({'name': 'scan.pdf', 'datas': 'bm90ZQ==',
                                    'res_model': 'mail.compose.message', 'res_id': 0})
        message = leave.message_post(body="Certificate", attachment_ids=posted.ids)
        self.assertEqual((posted.res_model, posted.res_id), ('hr.leave', leave.id))
        files = certificate | posted

        def shown_in_chatter(user):
            data = Store().add(message.with_user(user)).get_result()
            return {row['id'] for row in data.get('ir.attachment', [])}

        others = (self.manager,
                  self._user('medical.finance', 'ar_hr.group_finance_manager'),
                  self._user('medical.ops', 'ar_hr.group_operations_manager'))
        for user in others:
            with self.subTest(user=user.login):
                as_user = leave.with_user(user)
                self.assertEqual(as_user.holiday_status_id,
                                 self.env.ref('ar_leave.leave_type_sick'))
                self.assertEqual(as_user.request_date_from, leave.request_date_from)
                self.assertTrue(as_user.state)
                self.assertFalse(as_user.supported_attachment_ids)
                self.assertFalse(Attachment.with_user(user).search(
                    [('res_model', '=', 'hr.leave'), ('res_id', '=', leave.id)]))
                for record in files:
                    with self.assertRaises(AccessError):
                        record.with_user(user).check_access('read')
                    with self.assertRaises(AccessError):
                        self.env['ir.binary'].with_user(user)._find_record(res_id=record.id)
                self.assertFalse(shown_in_chatter(user) & set(files.ids))

        hr = self._user('medical.officer', 'hr.group_hr_user',
                        'hr_holidays.group_hr_holidays_user')
        self.assertEqual(leave.with_user(hr).supported_attachment_ids, files)
        files.with_user(hr).check_access('read')
        self.assertEqual(self.env['ir.binary'].with_user(hr)._find_record(res_id=certificate.id),
                         certificate)
        self.assertIn(posted.id, shown_in_chatter(hr))

    def test_annual_leave_attachments_stay_with_the_leave_manager(self):
        leave = self._leave('ar_leave.leave_type_annual')
        note = self.env['ir.attachment'].create({'name': 'note.pdf', 'datas': 'bm90ZQ==',
                                                 'res_model': 'hr.leave', 'res_id': leave.id})
        note.with_user(self.manager).check_access('read')
        self.assertEqual(leave.with_user(self.manager).supported_attachment_ids, note)