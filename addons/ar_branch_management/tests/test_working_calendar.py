"""Every branch's Working Hours calendar is six nine-hour days (54 a week), Administration's six
eight-hour ones (48), and every employee sits on their own branch's calendar -- at the owner's
request.

The correction has to wait for branch_company_id: a fresh company's default calendar is copied
from whichever company is "current" at that instant, so correcting by department.company_id
before a branch has its own company corrupts the very template every later branch's calendar gets
copied from. That is exactly the shape of bug this suite exists to catch -- it broke CI twice: once
on the crash from that early correction, once again because the fresh default it was copying from
turned out to have three rows a day (morning, lunch, afternoon) rather than the single block this
project's own production data has, and stretching each of those rows by nine hours came to
eighteen for the day, not nine.
"""
from odoo.tests import TransactionCase, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestWorkingCalendar(RetailHrCase, TransactionCase):

    def _branch(self, label):
        root = self.env.ref('ar_hr.branches_department')
        department = self.env['hr.department'].create({
            'name': "Calendar Branch %s" % label, 'parent_id': root.id,
            'branch_code': label,
        })
        department.action_create_branch_company()
        return department

    def test_a_department_still_sharing_the_groups_company_is_left_alone(self):
        """The guard this whole fix exists for: a branch not yet split into its own company must
        not have its calendar corrected, because at that point its calendar IS the group's -- the
        one every other branch's own calendar is about to be copied from."""
        root = self.env.ref('ar_hr.branches_department')
        department = self.env['hr.department'].create({
            'name': "Calendar Branch Unset", 'parent_id': root.id, 'branch_code': 'CH1',
        })
        group_calendar = self.env.ref('base.main_company').resource_calendar_id
        before = group_calendar.attendance_ids.ids

        self.env['hr.department']._retail_correct_branch_calendar_hours()

        self.assertFalse(department.branch_company_id)
        self.assertEqual(group_calendar.attendance_ids.ids, before)

    def test_the_correction_makes_every_branch_calendar_nine_hours_a_day(self):
        branch = self._branch('CH2')

        self.env['hr.department']._retail_correct_branch_calendar_hours()

        self.assertEqual(branch.branch_company_id.resource_calendar_id.hours_per_day, 9.0)

    def test_administration_is_six_eight_hour_days_and_named_48(self):
        """Administration works 48 hours a week, not the 40 of the default
        it was left on, Saturday to Thursday like the branches."""
        calendar = self.env.ref('hr.dep_administration').branch_company_id.resource_calendar_id

        self.env['hr.department']._retail_correct_branch_calendar_hours()

        self.assertEqual(calendar.hours_per_day, 8.0)
        self.assertEqual(sorted(calendar.attendance_ids.mapped('dayofweek')),
                         ['0', '1', '2', '3', '5', '6'])
        self.assertEqual(calendar.name, "الإدارة — 48 ساعة في الأسبوع")

    def test_a_branch_calendar_is_named_54_hours_not_the_defaults_40(self):
        """The name is what the employee form shows; the rows were already right while every
        branch still read "Standard 40 hours/week"."""
        branch = self._branch('CH8')

        self.env['hr.department']._retail_correct_branch_calendar_hours()

        self.assertEqual(branch.branch_company_id.resource_calendar_id.name,
                         "الفروع — 54 ساعة في الأسبوع")

    def test_a_split_shift_default_still_comes_out_to_nine_hours_not_eighteen(self):
        """The bug CI caught: a calendar with three rows a day (morning, lunch, afternoon) must
        not have each row stretched independently, or the day comes to eighteen hours."""
        branch = self._branch('CH7')
        calendar = branch.branch_company_id.resource_calendar_id
        calendar.attendance_ids.unlink()
        calendar.attendance_ids = [
            (0, 0, {'name': "Monday Morning", 'dayofweek': '0',
                    'hour_from': 8, 'hour_to': 12, 'day_period': 'morning'}),
            (0, 0, {'name': "Monday Lunch", 'dayofweek': '0',
                    'hour_from': 12, 'hour_to': 13, 'day_period': 'lunch'}),
            (0, 0, {'name': "Monday Afternoon", 'dayofweek': '0',
                    'hour_from': 13, 'hour_to': 17, 'day_period': 'afternoon'}),
        ]

        self.env['hr.department']._retail_correct_branch_calendar_hours()

        self.assertEqual(calendar.hours_per_day, 9.0)

    def test_running_it_twice_changes_nothing_the_second_time(self):
        branch = self._branch('CH6')
        Department = self.env['hr.department']

        Department._retail_correct_branch_calendar_hours()
        ids_after_first = branch.branch_company_id.resource_calendar_id.attendance_ids.ids
        Department._retail_correct_branch_calendar_hours()

        self.assertEqual(
            branch.branch_company_id.resource_calendar_id.attendance_ids.ids, ids_after_first,
            "a calendar that already matches must not be unlinked and recreated")

    def test_an_employee_is_backfilled_onto_their_own_branchs_calendar(self):
        branch = self._branch('CH4')
        employee = self._create_employee(
            department_id=branch.id, company_id=branch.branch_company_id.id)
        # Simulate the import artifact directly: everybody landed on Administration's calendar.
        employee.resource_calendar_id = self.env.ref('hr.dep_administration') \
            .branch_company_id.resource_calendar_id

        self.env['hr.employee']._retail_backfill_working_calendars()

        self.assertEqual(
            employee.resource_calendar_id, branch.branch_company_id.resource_calendar_id)

    def test_hr_changes_to_a_branch_calendar_survive_the_next_upgrade(self):
        """The rows were written back over on every upgrade, so whatever HR set was gone on the
        next deploy. They are written once."""
        branch = self._branch('CH9')
        calendar = branch.branch_company_id.resource_calendar_id
        Department = self.env['hr.department']
        Department._retail_correct_branch_calendar_hours()
        self.assertEqual(calendar.hours_per_day, 9.0)
        calendar.attendance_ids.filtered(lambda a: a.dayofweek == '3').hour_to = 15.0
        rows = calendar.attendance_ids.ids

        Department._retail_correct_branch_calendar_hours()

        self.assertEqual(calendar.attendance_ids.ids, rows)
        self.assertEqual(
            calendar.attendance_ids.filtered(lambda a: a.dayofweek == '3').hour_to, 15.0)

    def test_a_calendar_hr_chose_in_the_employees_own_branch_is_kept(self):
        """A part-timer on shorter hours of their own branch was put back on the branch default
        on every upgrade."""
        branch = self._branch('CH10')
        company = branch.branch_company_id
        employee = self._create_employee(department_id=branch.id, company_id=company.id)
        part_time = self.env['resource.calendar'].create({
            'name': "Part time CH10", 'company_id': company.id,
            'attendance_ids': self.env['hr.department']._retail_branch_attendance_template(6.0),
        })
        employee.resource_calendar_id = part_time

        self.env['hr.employee']._retail_backfill_working_calendars()

        self.assertEqual(employee.resource_calendar_id, part_time)

    def test_an_employee_already_on_the_right_calendar_is_left_alone(self):
        branch = self._branch('CH5')
        employee = self._create_employee(
            department_id=branch.id, company_id=branch.branch_company_id.id)
        employee.resource_calendar_id = branch.branch_company_id.resource_calendar_id
        version_write_date_before = employee.version_id.write_date

        self.env['hr.employee']._retail_backfill_working_calendars()

        self.assertEqual(employee.version_id.write_date, version_write_date_before)
