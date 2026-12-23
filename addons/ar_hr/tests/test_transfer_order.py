"""Transfers are read in the order of their days, not the order HR typed them in."""
from datetime import date

from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestTransferOrder(RetailHrCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        self.a, self.b, self.c = (Department.create({'name': 'Order Branch %s' % n,
                                                     'parent_id': root.id}) for n in 'ABC')
        self.employee = self._create_employee(name='Order Subject', department_id=self.a.id)

    def _transfer(self, day, to):
        self.env['retail.employee.transfer.wizard'].create({
            'employee_id': self.employee.id, 'kind': 'transfer', 'to_department_id': to.id,
            'date': day, 'reason': 'Needed there'}).action_confirm()

    def test_a_transfer_entered_late_for_an_earlier_day_takes_its_place_in_time(self):
        self._transfer(date(2026, 10, 10), self.b)
        # Entered afterwards, for a day before the one above: A -> C on Sep 1, then C -> B.
        self._transfer(date(2026, 9, 1), self.c)

        on = self.employee._retail_department_on
        self.assertEqual(on(date(2026, 8, 15)), self.a)
        self.assertEqual(on(date(2026, 9, 15)), self.c)
        self.assertEqual(on(date(2026, 10, 15)), self.b)
        # Today's branch is still the one of the latest day.
        self.assertEqual(self.employee.department_id, self.b)
        transfers = self.employee.retail_transfer_ids.sorted('date')
        self.assertEqual([(t.from_department_id, t.to_department_id) for t in transfers],
                         [(self.a, self.c), (self.c, self.b)])

    def test_each_transfer_files_its_whole_month(self):
        """Filed by month: moved on 1 September, the month from 21 August is
        C's; moved on 10 October, the month from 21 September is B's. The day worked is still read
        by the day itself."""
        self._transfer(date(2026, 9, 1), self.c)
        self._transfer(date(2026, 10, 10), self.b)
        filed = self.employee._retail_filed_department_on
        self.assertEqual([t.filed_from for t in self.employee.retail_transfer_ids.sorted(
            'date')], [date(2026, 8, 21), date(2026, 9, 21)])
        self.assertEqual((filed(date(2026, 8, 20)), filed(date(2026, 8, 25)),
                          filed(date(2026, 9, 25)), filed(date(2026, 10, 15))),
                         (self.a, self.c, self.b, self.b))
        self.assertEqual(self.employee._retail_department_on(date(2026, 8, 25)), self.a)

    def test_transfers_in_order_are_unchanged(self):
        self._transfer(date(2026, 9, 1), self.c)
        self._transfer(date(2026, 10, 10), self.b)
        on = self.employee._retail_department_on
        self.assertEqual((on(date(2026, 8, 15)), on(date(2026, 9, 15)), on(date(2026, 10, 15))),
                         (self.a, self.c, self.b))
        self.assertEqual(self.employee.department_id, self.b)
