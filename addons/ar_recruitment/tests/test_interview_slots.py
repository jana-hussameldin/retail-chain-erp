"""The HR interview booked from the job's hours, once HR approves the
application."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg2.errors

from odoo import SUPERUSER_ID, api
from odoo.exceptions import UserError
from odoo.sql_db import db_connect
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.ar_recruitment.models.retail_interview_slots import BOOKING_TURN_KEY

HR_GROUPS = 'base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user'

CAIRO = ZoneInfo('Africa/Cairo')


@tagged('post_install', '-at_install')
class TestInterviewSlots(TransactionCase):

    def setUp(self):
        super().setUp()
        # Nobody else's interview in the way: the slots are shared by every job.
        self.env['hr.applicant'].with_context(active_test=False).search(
            [('retail_interview_at', '!=', False)]).write({'retail_interview_at': False})
        self.job = self.env['hr.job'].create({'name': "Slots Cashier"})
        self.hr_user = new_test_user(self.env, login='rc_slots_hr', groups=HR_GROUPS)

    def _approve(self, applicant):
        applicant.with_user(self.hr_user).action_retail_approve_interview()
        return applicant

    def _apply(self, name, **values):
        return self._approve(self.env['hr.applicant'].create(dict(
            {'partner_name': name, 'job_id': self.job.id, 'partner_phone': '01000000002'},
            **values)))

    def _cairo(self, applicant):
        return applicant.retail_interview_at.replace(tzinfo=ZoneInfo('UTC')).astimezone(CAIRO)

    def test_a_job_opens_on_the_owners_hours(self):
        self.assertTrue(self.job.retail_auto_interview)
        self.assertEqual((self.job.retail_interview_from, self.job.retail_interview_to,
                          self.job.retail_interview_minutes),
                         (12.0, 15.0, 15))
        self.assertEqual(sorted(self.job.retail_interview_day_ids.mapped('code')),
                         ['0', '1', '2', '3', '5', '6'], "every day but Friday")

    def test_applicants_take_the_next_free_slots_in_turn(self):
        first, second = self._apply("Slot One"), self._apply("Slot Two")
        one, two = self._cairo(first), self._cairo(second)
        self.assertGreater(one.date(), datetime.now(CAIRO).date())
        self.assertNotEqual(one.weekday(), 4, "never on the day off")
        self.assertEqual((one.hour, one.minute), (12, 0))
        self.assertEqual(two - one, timedelta(minutes=15))
        self.assertTrue(first.stage_id, "booked applicants move to the HR interview")

    def test_a_full_day_moves_on_and_skips_the_day_off(self):
        self.job.write({'retail_interview_from': 12.0, 'retail_interview_to': 12.25})
        days = [self._cairo(self._apply("Day %d" % i)).date() for i in range(3)]
        self.assertEqual(len(set(days)), 3)
        self.assertTrue(all(day.weekday() != 4 for day in days))

    def test_nothing_is_booked_before_approval_nor_for_a_job_turned_off(self):
        hand = self.env['hr.applicant'].create({'partner_name': "By Hand", 'job_id': self.job.id})
        self.assertFalse(hand.retail_interview_at, "an application books nothing by itself")
        self.job.retail_auto_interview = False
        off = self._apply("Off")
        self.assertTrue(off.retail_interview_approved)
        self.assertFalse(off.retail_interview_at, "no hours on the job: HR sets it by hand")

    def test_one_national_id_holds_one_booking_per_job(self):
        def apply(job):
            return self._approve(self.env['hr.applicant'].create({
                'partner_name': "Slot Repeat", 'job_id': job.id, 'partner_phone': '01000000002',
                'id_card_number': '29901011234567'}))
        first, repeats = apply(self.job), apply(self.job) | apply(self.job)
        self.assertTrue(first.retail_interview_at)
        self.assertFalse(repeats.filtered('retail_interview_at'))
        other_job = self.env['hr.job'].create({'name': "Slots Butcher"})
        self.assertTrue(apply(other_job).retail_interview_at,
                        "another job is another interview")
        first.active = False
        self.assertTrue(apply(self.job).retail_interview_at,
                        "once the booked one is closed, a new application is booked again")

    def test_a_longer_interview_of_another_job_is_not_booked_over(self):
        """only the very minute counted, so a half-hour interview at 12:00 left
        12:15 free for a quarter-hour job, and HR had two candidates in the room."""
        manager_job = self.env['hr.job'].create({'name': "Slots Branch Manager",
                                                 'retail_interview_minutes': 30})
        long_one = self._approve(self.env['hr.applicant'].create({
            'partner_name': "Slot Long", 'job_id': manager_job.id,
            'partner_phone': '01000000003'}))
        short_one = self._apply("Slot Short")

        self.assertEqual((self._cairo(long_one).hour, self._cairo(long_one).minute), (12, 0))
        self.assertEqual(short_one.retail_interview_at - long_one.retail_interview_at,
                         timedelta(minutes=30), "after the half hour, not at 12:15")

        board = short_one.with_user(self.hr_user).retail_interview_slots
        slots = board['days'][0]['slots']
        self.assertEqual([(s['label'], s['taken']) for s in slots[:3]],
                         [('12:00', True), ('12:15', True), ('12:30', False)])
        with self.assertRaises(UserError):
            short_one.with_user(self.hr_user).action_retail_choose_slot(slots[1]['value'])

    def test_a_slot_is_free_only_clear_of_every_interview(self):
        Applicant = self.env['hr.applicant']
        noon = datetime(2026, 11, 1, 10, 0)
        taken = [(noon, noon + timedelta(minutes=30))]
        for minutes_after, minutes, free in ((-15, 15, True), (-10, 15, False), (15, 15, False),
                                             (29, 5, False), (30, 15, True)):
            moment = noon + timedelta(minutes=minutes_after)
            self.assertEqual(Applicant._retail_slot_free(moment, minutes, taken), free,
                             (minutes_after, minutes))

    def test_the_previous_branch_offers_branches_only(self):
        field = self.env['hr.applicant']._fields['previous_branch_id']
        domain = field.domain(self.env['hr.applicant']) if callable(field.domain) else field.domain
        self.assertEqual(domain, self.env['hr.department']._retail_branches_domain())

    def test_the_interview_days_are_chosen_one_by_one(self):
        """"""
        saturday = self.env.ref('ar_recruitment.weekday_sat')
        self.job.retail_interview_day_ids = saturday
        days = {self._cairo(self._apply("Saturday %d" % i)).weekday() for i in range(3)}
        self.assertEqual(days, {5})

    def test_the_hours_read_on_a_twelve_hour_clock(self):
        """."""
        job = self.job.with_context(lang='en_US')
        labels = dict(job._fields['retail_interview_to_time']._description_selection(job.env))
        self.assertEqual(job.retail_interview_to_time, '15:00')
        self.assertEqual(labels['15:00'], '3:00 PM')
        self.assertEqual(labels['12:00'], '12:00 PM')

        job.retail_interview_to_time = '14:30'
        self.assertEqual(self.job.retail_interview_to, 14.5)


@tagged('post_install', '-at_install')
class TestInterviewBookingTurns(TransactionCase):
    """Two bookings at once. Each Odoo transaction reads the database as it
    was when it began (REPEATABLE READ): the advisory lock made the second wait for the first,
    then let it book the slot the first had just taken, which it could not see. Two real
    connections, outside the test's own transaction, are the only way to show it."""

    def _turn(self, cr):
        api.Environment(cr, SUPERUSER_ID, {})['hr.applicant']._retail_lock_slots()

    def test_a_booking_finished_meanwhile_sends_the_other_back_to_try_again(self):
        db = db_connect(self.env.cr.dbname)
        first, second, again = db.cursor(), db.cursor(), db.cursor()
        try:
            second.execute("SELECT 1")  # the second transaction's view is taken here
            self._turn(first)
            first.commit()
            serialization = self.assertRaises(psycopg2.errors.SerializationFailure,
                                              msg="Odoo retries a request on this error")
            with serialization, mute_logger('odoo.sql_db'):
                self._turn(second)
            second.rollback()
            # The retry: a new transaction, which sees the first booking, takes its turn.
            self._turn(again)
            self._turn(again)
            again.commit()
        finally:
            for cr in (first, second, again):
                cr.rollback()
            again.execute("DELETE FROM ir_config_parameter WHERE key = %s", [BOOKING_TURN_KEY])
            again.commit()
            for cr in (first, second, again):
                cr.close()
