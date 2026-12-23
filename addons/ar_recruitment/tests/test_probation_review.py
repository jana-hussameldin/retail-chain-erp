"""HR's review before probation ends, and the leaving checklist."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestProbationReview(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create({'name': "Probation Branch",
                                                        'parent_id': root.id})
        self.hr = new_test_user(self.env, login='rc_prob_hr',
                                groups='base.group_user,hr.group_hr_user')
        today = fields.Date.context_today(self.env['hr.employee'])
        # Hired three months ago less five days: probation ends in five days.
        self.employee = self.env['hr.employee'].create({
            'name': "On Probation", 'department_id': self.branch.id,
            'hire_date': today - timedelta(days=85)})
        self.Review = self.env['retail.probation.review']

    def test_the_review_is_made_before_probation_ends_and_only_once(self):
        self.assertTrue(self.employee.retail_probation_end)
        made = self.Review._cron_retail_probation_reviews()
        review = made.filtered(lambda r: r.employee_id == self.employee)
        self.assertEqual(len(review), 1)
        self.assertEqual(review.department_id, self.branch)
        self.assertTrue(review.line_ids, "the criteria of the job's evaluation template")
        again = self.Review._cron_retail_probation_reviews()
        self.assertFalse(again.filtered(lambda r: r.employee_id == self.employee))

    def test_hr_rates_the_person_and_decides(self):
        review = self.Review._retail_new_for(self.employee)
        as_hr = review.with_user(self.hr)
        with self.assertRaises(UserError):
            as_hr.action_decide()                       # no verdict yet
        as_hr.write({'verdict': 'end'})
        with self.assertRaises(UserError):
            as_hr.action_decide()                       # no scores yet
        as_hr.line_ids.write({'score': '-1'})
        as_hr.action_decide()
        self.assertEqual((review.state, review.decided_by), ('done', self.hr))
        self.assertTrue(review.activity_ids, "ending the service gives HR a task")

    def test_the_review_is_hrs_alone(self):
        """(SEC-1): the form showed the employee and the dates read-only, but
        they could be written over RPC."""
        review = self.Review._retail_new_for(self.employee)
        leader = new_test_user(self.env, login='rc_prob_leader',
                               groups='base.group_user,ar_hr.group_team_leader')
        self.assertFalse(self.Review.with_user(leader).has_access('read'))
        other = self.env['hr.employee'].create({'name': "Somebody Else"})
        for vals in ({'employee_id': other.id}, {'hire_date': '2026-01-01'},
                     {'state': 'done'}, {'decided_by': self.hr.id}):
            with self.subTest(vals=vals), self.assertRaises(UserError):
                review.with_user(self.hr).write(vals)
        # Any review_id at all: the guard refuses the field, not one particular value.
        with self.assertRaises(UserError):
            review.line_ids[:1].with_user(self.hr).write({'review_id': review.id})
        self.assertEqual((review.employee_id, review.state), (self.employee, 'draft'))

    def test_nothing_changes_once_it_is_decided(self):
        review = self.Review._retail_new_for(self.employee)
        as_hr = review.with_user(self.hr)
        as_hr.write({'verdict': 'confirm', 'feedback': "On time every day"})
        as_hr.line_ids.write({'score': '1'})
        as_hr.action_decide()

        for vals in ({'verdict': 'end'}, {'feedback': "changed after the decision"}):
            with self.subTest(vals=vals), self.assertRaises(UserError):
                as_hr.write(vals)
        with self.assertRaises(UserError):
            as_hr.line_ids.write({'score': '-2'})
        self.assertEqual(set(review.line_ids.mapped('score')), {'1'})


@tagged('post_install', '-at_install')
class TestLeavingChecklist(TransactionCase):

    def test_the_checklist_names_what_is_still_open(self):
        employee = self.env['hr.employee'].create({'name': "Leaving Subject"})
        today = fields.Date.context_today(employee)
        resignation = self.env['retail.resignation'].create({
            'employee_id': employee.id, 'reason': "Moving away",
            'last_working_day': today + timedelta(days=20),
            'custody_ids': [(0, 0, {'name': "Locker key"})]})
        self.assertGreaterEqual(resignation.exit_open, 1)
        self.assertIn("Locker key", resignation.exit_html)
        resignation.custody_ids.returned = True
        self.assertNotIn("Locker key", resignation.exit_html)
