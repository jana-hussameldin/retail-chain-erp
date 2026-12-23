"""An unpaid leave says why, and childcare leave keeps to Article 57 of Labour
Law 14/2025: a year of service first, up to two years, three times at most, two years apart."""
from datetime import date
from itertools import count

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestUnpaidLeaveReason(TransactionCase):

    def setUp(self):
        super().setUp()
        branch = self.env['hr.department'].create({
            'name': "Unpaid Reason Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        n = next(_SERIAL)
        self.employee = self.env['hr.employee'].create({
            'name': "Unpaid Reason Person %s" % n, 'department_id': branch.id,
            'sex': 'female', 'hire_date': date(2020, 1, 1),
            'private_phone': '01012345678', 'identification_id': '29601019%06d' % n})
        self.unpaid = self.env.ref('ar_leave.leave_type_unpaid')

    def _leave(self, start, end, **values):
        return self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create(dict({
            'employee_id': self.employee.id, 'holiday_status_id': self.unpaid.id,
            'request_date_from': start, 'request_date_to': end, 'state': 'confirm'}, **values))

    def test_an_unpaid_leave_without_a_reason_is_refused(self):
        with self.assertRaises(ValidationError):
            self._leave(date(2026, 9, 1), date(2026, 9, 2))

    def test_other_needs_the_details_written(self):
        with self.assertRaises(ValidationError):
            self._leave(date(2026, 9, 1), date(2026, 9, 2), retail_unpaid_reason='other')
        leave = self._leave(date(2026, 9, 1), date(2026, 9, 2), retail_unpaid_reason='other',
                            retail_unpaid_details="Moving house")
        self.assertEqual(leave.retail_unpaid_details, "Moving house")

    def test_personal_circumstances_need_nothing_more(self):
        leave = self._leave(date(2026, 9, 1), date(2026, 9, 2),
                            retail_unpaid_reason='personal')
        self.assertTrue(leave.retail_is_unpaid)

    def test_another_kind_of_leave_asks_for_no_reason(self):
        leave = self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_bereavement').id,
            'request_date_from': date(2026, 9, 1), 'request_date_to': date(2026, 9, 2),
            'state': 'confirm'})
        self.assertFalse(leave.retail_is_unpaid)

    def test_childcare_is_the_mothers_leave(self):
        self.employee.sex = 'male'
        with self.assertRaises(ValidationError):
            self._leave(date(2026, 9, 1), date(2026, 9, 30), retail_unpaid_reason='childcare')

    def test_childcare_waits_for_a_year_of_service(self):
        self.employee.hire_date = date(2026, 3, 1)
        with self.assertRaises(ValidationError):
            self._leave(date(2026, 9, 1), date(2026, 9, 30), retail_unpaid_reason='childcare')

    def test_childcare_is_two_years_at_most(self):
        self._leave(date(2026, 1, 1), date(2027, 12, 31), retail_unpaid_reason='childcare')
        with self.assertRaises(ValidationError):
            self._leave(date(2030, 1, 1), date(2032, 1, 1), retail_unpaid_reason='childcare')

    def test_two_childcare_leaves_are_two_years_apart(self):
        self._leave(date(2021, 6, 1), date(2021, 12, 31), retail_unpaid_reason='childcare')
        with self.assertRaises(ValidationError):
            self._leave(date(2023, 6, 1), date(2023, 7, 1), retail_unpaid_reason='childcare')
        self._leave(date(2024, 1, 1), date(2024, 2, 1), retail_unpaid_reason='childcare')

    def test_childcare_is_three_times_in_a_career(self):
        for year in (2021, 2024, 2027):
            self._leave(date(year, 1, 1), date(year, 2, 1), retail_unpaid_reason='childcare')
        with self.assertRaises(ValidationError):
            self._leave(date(2030, 1, 1), date(2030, 2, 1), retail_unpaid_reason='childcare')
