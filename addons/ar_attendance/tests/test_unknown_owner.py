"""Who an unknown terminal number probably is: offered with the reason,
never linked without HR."""
from datetime import date, datetime, timedelta

from odoo.tests import tagged

from .common import RetailAttendanceCase

FIRST = date(2026, 9, 6)


@tagged('post_install', '-at_install')
class TestUnknownOwner(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Unknown Owner Branch")
        self.device = self._device(department=self.branch)
        self.other_device = self._device(department=self.branch)

        def person(name, hired):
            return self._employee(name=name, department_id=self.branch.id, hire_date=hired)

        self.enrolled = person("Owner Enrolled", date(2020, 1, 1))
        self._enrol(self.device, '1', self.enrolled)
        self.new_hire = person("Owner New Hire", FIRST - timedelta(days=3))
        self.scanning = person("Owner Scanning Elsewhere", date(2020, 1, 1))
        self._enrol(self.other_device, '5', self.scanning)
        self.later = person("Owner Hired Later", FIRST + timedelta(days=30))
        for n in range(5):
            moment = datetime.combine(FIRST + timedelta(days=n), datetime.min.time()) \
                + timedelta(hours=7)
            self._punch(self.device, '99', when=moment)
            self._punch(self.other_device, '5', when=moment)

    def test_the_new_hire_with_no_scans_of_their_own_comes_first(self):
        suggestions = self.env['retail.attendance.punch']._retail_suggest_owners(
            self.device, '99')
        people = [employee for employee, _score, _reasons in suggestions]
        self.assertEqual(people[0], self.new_hire)
        self.assertNotIn(self.enrolled, people, "already enrolled on that terminal")
        self.assertNotIn(self.scanning, people, "scanning under their own number those days")
        self.assertNotIn(self.later, people, "hired after the number was already scanning")
        self.assertTrue(any('joined on' in reason for reason in suggestions[0][2]))

    def test_the_link_dialog_offers_them_and_picks_nobody(self):
        punches = self.env['retail.attendance.punch'].search(
            [('device_id', '=', self.device.id), ('device_user_id', '=', '99')])
        values = self.env['retail.punch.link.wizard'].with_context(
            active_ids=punches.ids).default_get(['punch_ids', 'suggested_employee_ids', 'suggestion_note',
                                     'employee_id'])
        self.assertIn(self.new_hire.id, values['suggested_employee_ids'][0][2])
        self.assertIn("Owner New Hire", values['suggestion_note'])
        self.assertFalse(values.get('employee_id'))
