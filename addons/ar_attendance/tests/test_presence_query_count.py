"""The today board must not cost a query per employee.

The roster and the branch policy were both looked up inside the per-employee loop -- the roster a
search each, the policy a search per ancestor as it walked up the department tree. That put the
board at roughly two to four queries per active employee, growing with every hire and every new
branch, and it is the screen that gets opened in front of people.

These assert the shape of the cost, not a magic number: adding more employees to the same branch
must not add queries.
"""
from freezegun import freeze_time

from odoo.tests import tagged

from .common import RetailAttendanceCase

NOW = '2026-09-21 07:00:00'
DAY = '2026-09-21'


@tagged('post_install', '-at_install')
class TestPresenceQueryCount(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Query Count Branch", parent_id=root.id)
        Policy = self.env['retail.branch.policy']
        Policy.search([('department_id', '=', self.branch.id)]).unlink()
        Policy.create({'department_id': self.branch.id, 'shift_policy': 'roster'})
        self.device = self._device(department=self.branch, serial_number='QCOUNT001')
        self.shift = self.env['retail.shift.type'].create({
            'name': 'QCOUNT', 'code': 'QCOUNT_%s' % self.env.uid, 'hour_from': 8.0,
            'hour_to': 17.0, 'shift_family': 'morning', 'effective_date': '2024-01-01'})

    def _people(self, how_many):
        made = self.env['hr.employee']
        for index in range(how_many):
            person = self._employee("QCount %s" % index, department_id=self.branch.id,
                                    badge=False)
            self._enrol(self.device, 'Q%s' % person.id, person)
            self.env['retail.shift.roster'].create(
                {'employee_id': person.id, 'date': DAY, 'shift_type_id': self.shift.id})
            made |= person
        return made

    def _queries_for(self, how_many):
        self._people(how_many)
        Presence = self.env['hr.employee']
        self.env.invalidate_all()
        with freeze_time(NOW):
            # Warm whatever is shared and not per-employee, so the delta below is only the loop.
            Presence._retail_today_details()
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            Presence._retail_today_details()
            return self.env.cr.sql_log_count - before

    def test_more_people_in_the_same_branch_do_not_cost_more_queries(self):
        first = self._queries_for(3)

        second = self._queries_for(12)

        self.assertLessEqual(
            second, first + 4,
            "the board costs a query per employee again: %s queries for 3 people, %s for 15. "
            "The roster or the branch policy has gone back inside the loop." % (first, second))

    def test_the_board_still_says_the_same_thing_about_everybody(self):
        people = self._people(4)

        with freeze_time(NOW):
            details = self.env['hr.employee']._retail_today_details()

        for person in people:
            self.assertIn(person.id, details)
            self.assertEqual(details[person.id]['reason'], 'roster')
            self.assertEqual(details[person.id]['shift'], self.shift)


@tagged('post_install', '-at_install')
class TestBatchPolicyResolverAgreesWithTheOneAtATime(RetailAttendanceCase):
    """The batch resolver is only safe if it gives the same answer as _for_department.

    It replaces a walk that searched once per ancestor with the same walk done in memory, so the
    thing worth asserting is not the query count here -- it is that the answer never differs.
    """

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.Policy = self.env['retail.branch.policy']
        self.branch = self._department("Resolver Branch", parent_id=root.id)
        self.child = self._department("Resolver Child", parent_id=self.branch.id)
        self.grandchild = self._department("Resolver Grandchild", parent_id=self.child.id)
        self.orphan = self._department("Resolver Orphan")
        self.Policy.search([('department_id', 'in',
                             (self.branch | self.child | self.grandchild | self.orphan).ids)
                            ]).unlink()

    def _agree(self, departments):
        batch = self.Policy._retail_policies_by_department(departments)
        for department in departments:
            with self.subTest(department=department.name):
                self.assertEqual(batch.get(department.id, self.Policy.browse()),
                                 self.Policy._for_department(department))

    def test_a_policy_on_the_branch_reaches_everything_under_it(self):
        self.Policy.create({'department_id': self.branch.id, 'shift_policy': 'roster'})

        self._agree(self.branch | self.child | self.grandchild)

    def test_the_nearest_ancestor_wins_over_a_further_one(self):
        far = self.Policy.create(
            {'department_id': self.branch.id, 'shift_policy': 'roster'})
        near = self.Policy.create(
            {'department_id': self.child.id, 'shift_policy': 'roster'})

        self._agree(self.branch | self.child | self.grandchild)
        # One call covering all three, because the result only holds the departments it was
        # asked about -- asking about the grandchild alone and then reading the branch out of
        # the answer is a KeyError, which is what the first version of this test did.
        batch = self.Policy._retail_policies_by_department(
            self.branch | self.child | self.grandchild)
        self.assertEqual(batch[self.grandchild.id], near,
                         "the grandchild took the branch's policy over its own parent's")
        self.assertEqual(batch[self.child.id], near)
        self.assertEqual(batch[self.branch.id], far)

    def test_no_policy_anywhere_in_the_chain_is_nothing_not_a_guess(self):
        self._agree(self.orphan | self.grandchild)
        batch = self.Policy._retail_policies_by_department(self.orphan)
        self.assertFalse(batch[self.orphan.id])

    def test_an_employee_with_no_department_resolves_to_nothing(self):
        batch = self.Policy._retail_policies_by_department(
            self.env['hr.department'].browse())

        self.assertEqual(batch, {})
