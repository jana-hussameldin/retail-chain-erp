"""The hourly run judges only what changed, inside the previous and current financial month."""
from datetime import timedelta

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestRejudge(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.Mark = self.env['retail.attendance.rejudge']
        self.day = self.Day._retail_local_today() - timedelta(days=3)

    def _marks(self):
        return self.Mark.search([('employee_id', '=', self.employee.id)])

    def test_a_new_attendance_marks_its_day_and_the_hourly_run_judges_it(self):
        self._roster()
        self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        self._punch(self.device, 'D1', when='%s 14:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._day().unlink()
        self.assertIn(self.day, self._marks().mapped('date'))

        self.Day._cron_rejudge()

        record = self._day()
        self.assertTrue(record.attendance_ids)
        self.assertFalse(record.missing_punch)
        self.assertFalse(self._marks(), "the marks it judged are cleared")

    def test_a_day_before_the_previous_month_is_left_alone(self):
        old = self.Day._retail_live_floor() - timedelta(days=5)
        self.day = old
        self._roster()   # saving the roster judges the day itself; the question is the cron
        self._day().unlink()
        self.Mark._mark([(self.employee.id, old)])

        self.Day._cron_rejudge()

        self.assertFalse(self._day(), "only the previous and current month are judged again")

    def test_one_employee_the_rules_trip_over_does_not_stop_the_others(self):
        """The whole hourly run failed, every hour, on one person's data."""
        from unittest.mock import patch
        other = self._employee(name="Rejudge Other", badge=False)
        other.department_id = self.branch
        self._enrol(self.device, 'D2', other)
        for employee in (self.employee, other):
            self.Roster.create({'employee_id': employee.id, 'date': self.day,
                                'shift_type_id': self.shift.id})
        self.Day.search([('employee_id', 'in', (self.employee | other).ids)]).unlink()
        self.Mark._mark([(self.employee.id, self.day), (other.id, self.day)])
        Day = type(self.Day)
        original = Day._build_for_employee

        def failing(day_model, employee, *args):
            if employee == self.employee:
                raise ValueError("data the rules trip over")
            return original(day_model, employee, *args)

        with patch.object(Day, '_build_for_employee', failing), self.assertLogs(
                'odoo.addons.ar_attendance.models.retail_attendance_day', level='ERROR'):
            self.Day._cron_rejudge()

        self.assertTrue(self.Day.search([('employee_id', '=', other.id), ('date', '=', self.day)]))
        self.assertTrue(self._marks(), "the one that failed keeps its mark for the next run")

    def test_the_nightly_net_marks_everybody_from_the_previous_month(self):
        self.Day._cron_mark_live_window()

        self.assertIn(self.Day._retail_live_floor(), self._marks().mapped('date'))
