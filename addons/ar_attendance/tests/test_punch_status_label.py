"""What a scan's status is called on screen.

A scan that pairing turned into attendance by itself is "normal attendance". "Converted to
attendance" is for the scans a person confirmed by hand, so that the two are not read as the same
act. It is wording only: the state, the matching and the pairing are exactly as they were.
"""
from datetime import datetime

from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestPunchStatusLabel(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.department = self._department("Label Branch")
        self.device = self._device(self.department)
        self.employee = self._employee("Label Employee", department_id=self.department.id)
        self._enrol(self.device, '55', self.employee)
        self.Punch = self.env['retail.attendance.punch']

    def _paired_by_itself(self):
        self._punch(self.device, '55', when=datetime(2026, 8, 10, 6, 0, 0))
        self._punch(self.device, '55', when=datetime(2026, 8, 10, 14, 0, 0))
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        return self.Punch.search([('employee_id', '=', self.employee.id)])

    def _confirmed_by_hand(self):
        punch = self._punch(self.device, '55', when=datetime(2026, 8, 11, 6, 5, 0))
        punch.write({'employee_id': self.employee.id, 'state': 'review',
                     'error_message': "No check-out was recorded after this scan."})
        hr = self._user_in('hr.group_hr_user', 'label.hr')
        self.env['retail.manual.attendance.wizard'].with_user(hr).with_context(
            active_ids=punch.ids).create({
                'note': "Only one scan; employee confirmed a full day.",
                'check_in': datetime(2026, 8, 11, 6, 5, 0),
                'check_out': datetime(2026, 8, 11, 15, 0, 0),
                'punch_ids': [(6, 0, punch.ids)],
                'employee_id': self.employee.id,
            }).action_confirm()
        return punch

    def test_a_pair_the_engine_made_by_itself_is_normal_attendance(self):
        punches = self._paired_by_itself()

        self.assertEqual(set(punches.mapped('state')), {'processed'}, "the state is untouched")
        self.assertEqual(set(punches.mapped('state_display')), {'paired'})

    def test_a_scan_confirmed_by_hand_is_converted_to_attendance(self):
        punch = self._confirmed_by_hand()

        self.assertEqual(punch.state, 'processed', "the state is untouched")
        self.assertEqual(punch.state_display, 'manual')

    def test_the_two_are_told_apart_in_a_search(self):
        auto = self._paired_by_itself()
        by_hand = self._confirmed_by_hand()

        self.assertEqual(self.Punch.search([('state_display', '=', 'paired')]) & (auto | by_hand), auto)
        self.assertEqual(self.Punch.search([('state_display', '=', 'manual')]) & (auto | by_hand), by_hand)

    def test_every_other_status_reads_as_it_always_did(self):
        waiting = self._punch(self.device, '55', when=datetime(2026, 8, 12, 6, 0, 0))
        unknown = self._punch(self.device, '9999', when=datetime(2026, 8, 12, 6, 1, 0))

        for punch in waiting | unknown:
            self.assertEqual(punch.state_display, punch.state)

    def test_the_labels_in_english_and_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.env['ir.module.module']._load_module_terms(['ar_attendance'], ['ar_001'])
        field = self.Punch._fields['state_display']

        english = dict(field._description_selection(self.env(context={'lang': 'en_US'})))
        arabic = dict(field._description_selection(self.env(context={'lang': 'ar_001'})))

        self.assertEqual(english['paired'], "Normal Attendance")
        self.assertEqual(english['manual'], "Converted to Attendance")
        self.assertEqual(arabic['paired'], "حضور عادي")
        self.assertEqual(arabic['manual'], "محوّل لحضور")

    def test_the_punch_list_shows_the_worded_status_and_can_group_by_it(self):
        list_arch = self.Punch.get_view(view_type='list')['arch']
        search_arch = self.Punch.get_view(view_type='search')['arch']

        self.assertIn('state_display', list_arch)
        self.assertIn("'group_by': 'state_display'", search_arch)
        self.Punch.read_group([], ['state_display'], ['state_display'])
