"""The upgrade to «المتمم» judges the open financial month again, so it does not mix
early leave on the ladder with early leave as time not worked. A month a confirmed payslip has
already paid stays as it was paid."""
from datetime import date

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_motammem import MotammemSetup

OLD_RULE = {'state': 'warning', 'excess_minutes': 60, 'motammem_minutes': 0}


@tagged('post_install', '-at_install')
class TestMotammemOpenMonth(MotammemSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.paid = self._employee(name="Open Month Paid", badge=False)
        self.paid.department_id = self.branch
        self._enrol(self.device, 'D2', self.paid)
        for employee, user in ((self.employee, 'D1'), (self.paid, 'D2')):
            self.Roster.create({'employee_id': employee.id, 'date': '2026-10-10',
                                'shift_type_id': self.shift.id})
            for clock in ('09:00', '16:00'):                  # an hour early
                self._punch(self.device, user, when=self._utc('2026-10-10', clock))
        self.Punch._cron_build_attendances(employee_ids=(self.employee | self.paid).ids)
        self.Day._cron_build_days(employee_ids=(self.employee | self.paid).ids)
        self.open_day = self._on('2026-10-10')
        self.paid_day = self.Day.search([('employee_id', '=', self.paid.id),
                                         ('date', '=', '2026-10-10')])
        # As the rules left them: the early hour on the ladder.
        (self.open_day | self.paid_day).write(OLD_RULE)
        slip = self.env['hr.payslip'].create({
            'employee_id': self.paid.id, 'date_from': date(2026, 9, 21),
            'date_to': date(2026, 10, 20)})
        self.env.flush_all()
        self.env.cr.execute("UPDATE hr_payslip SET state = 'done' WHERE id = %s", (slip.id,))
        self.env.invalidate_all()

    def test_an_open_day_moves_from_the_ladder_to_motammem(self):
        self.Day._retail_rebuild_open_month(anchor=date(2026, 10, 10))

        self.assertEqual((self.open_day.state, self.open_day.excess_minutes,
                          self.open_day.motammem_minutes), ('ok', 0, 60))

    def test_a_day_a_confirmed_payslip_paid_is_untouched(self):
        self.Day._retail_rebuild_open_month(anchor=date(2026, 10, 10))

        self.assertEqual((self.paid_day.state, self.paid_day.excess_minutes,
                          self.paid_day.motammem_minutes), ('warning', 60, 0))

    def test_another_month_is_left_alone(self):
        self.Day._retail_rebuild_open_month(anchor=date(2026, 11, 25))

        self.assertEqual((self.open_day.state, self.open_day.motammem_minutes), ('warning', 0))
