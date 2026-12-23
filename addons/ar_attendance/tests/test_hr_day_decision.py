"""HR decides an attendance day by hand.

The calculation stays automatic; the decision goes on top of it, holds through every
recalculation, keeps the system's own result beside it, and comes off only when HR takes it back.
HR officers only, never on their own day, and only in a month still open.

August 2026 in Cairo is UTC+3: a scan at 06:00 UTC is 09:00 on the wall, the start of the
09:00-17:00 shift."""
from datetime import date, timedelta

from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from odoo.addons.ar_attendance.models.retail_attendance_day_escalation import (
    SPLIT_BALANCE_FROM)
from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestHrDayDecision(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.policy.write({'grace_minutes': 15})
        self.hr = self._user_in('hr.group_hr_user', 'decision.hr')
        self.manager = self._user_in('ar_hr.group_team_leader', 'decision.bm')
        self.Mission = self.env['retail.attendance.mission'].sudo()

    # ------------------------------------------------------------------ helpers

    def _rostered(self, *days):
        for day in days:
            self.Roster.create({'employee_id': self.employee.id, 'date': day,
                                'shift_type_id': self.shift.id})

    def _scan(self, day, time='06:00:00'):
        self._punch(self.device, 'D1', when='%s %s' % (day, time))
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

    def _on(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def _decide(self, day, choice, reason="The branch manager told HR", days=0.0, user=None):
        return self._on(day).with_user(user or self.hr)._retail_set_hr_decision(
            choice, reason, days)

    def _absent_day(self):
        self._rostered(self.day)
        self._evaluate()
        record = self._day()
        self.assertEqual((record.state, record.deduction_days), ('absent', 1.5))
        return record

    # ------------------------------------------------------------------ each choice

    def test_present_for_a_full_day_holds_through_every_rebuild(self):
        record = self._absent_day()

        self._decide(self.day, 'present')

        self.assertEqual((record.state, record.deduction_days), ('ok', 0.0))
        self.assertEqual(record.final_deduction_days, 0.0)
        self.assertEqual(record.final_banner,
                         "HR decision: Present, full day — The branch manager told HR")
        self.assertEqual(record.hr_decision_by, self.hr)
        self.assertTrue(record.hr_decision_on)
        self.assertEqual(record.auto_state, 'absent', "the system's own result stays beside it")
        self.assertEqual(record.auto_deduction_days, 1.5)
        self.assertEqual(record.hr_system_result, "Absent, 1.5 day(s) deducted")
        self.assertIn("Decided by hand by decision.hr", record.explanation)
        self.assertIn("The branch manager told HR", record.explanation)
        self.assertEqual(record.ladder_step, "Present, full day, by HR: nothing deducted")

        self._evaluate()
        self._evaluate()
        self.assertEqual((record.state, record.deduction_days), ('ok', 0.0))
        self.assertEqual(record.hr_decision, 'present')

    def test_back_to_the_automatic_calculation(self):
        record = self._absent_day()
        self._decide(self.day, 'present')

        record.with_user(self.hr).action_hr_decision_revert()

        self.assertFalse(record.hr_decision)
        self.assertFalse(record.hr_decision_reason)
        self.assertEqual((record.state, record.deduction_days), ('absent', 1.5))
        self.assertFalse(record.auto_state)
        self.assertEqual(record.hr_system_result, "Absent, 1.5 day(s) deducted")

    def test_absent_without_permission_over_a_forgotten_punch(self):
        self._rostered(self.day)
        self._scan(self.day)
        self._evaluate()
        record = self._day()
        self.assertTrue(record.missing_punch)
        self.assertEqual(record.state, 'warning')

        self._decide(self.day, 'unexcused')

        self.assertEqual((record.state, record.deduction_days), ('absent', 1.5))
        self.assertFalse(record.missing_punch)
        self.assertEqual(record._retail_disciplinary_days(), 0.5,
                         "the half day on top of the day not worked, as today")
        self.assertEqual(record.hr_system_result, "Forgotten punch: Warning, nothing deducted")
        self._evaluate()
        self.assertEqual(record.state, 'absent')

    def test_a_rest_day_is_no_absence(self):
        record = self._absent_day()

        self._decide(self.day, 'rest')

        self.assertEqual((record.state, record.deduction_days), ('rest', 0.0))
        self.assertEqual(record.ladder_step, "Rest day, by HR: nothing deducted")
        self._evaluate()
        self.assertEqual(record.state, 'rest')

    def test_a_manual_deduction_is_no_penalty_and_no_step_of_the_lateness_ladder(self):
        """its own line, outside the five-day cap."""
        self.policy.write({'permission_balance_minutes': 0})
        self._rostered('2026-08-03', '2026-08-04')
        self._scan('2026-08-04', '06:30:00')            # 09:30, half an hour late
        self._scan('2026-08-04', '14:00:00')            # 17:00
        self._evaluate()
        self.assertEqual(self._on('2026-08-04').state, 'warning')

        self._decide('2026-08-03', 'deduction', days=0.5)

        deducted = self._on('2026-08-03')
        self.assertEqual((deducted.state, deducted.deduction_days), ('deduction', 0.5))
        self.assertEqual(deducted.final_deduction_days, 0.5)
        self.assertEqual(deducted._retail_disciplinary_days(), 0.0)
        self.assertEqual(deducted._retail_manual_deduction_days(), 0.5)
        self.assertEqual(self._on('2026-08-04').state, 'warning',
                         "the next late day is still the first violation")
        self.assertEqual(self._on('2026-08-04').violation_sequence, 1)

    def test_a_manual_deduction_needs_a_sensible_number_of_days(self):
        self._absent_day()
        for days in (0.0, -1.0, 15.0):
            with self.subTest(days=days), self.assertRaises(UserError):
                self._decide(self.day, 'deduction', days=days)
        self.assertFalse(self._day().hr_decision)

    def test_an_official_errand_records_one_and_taking_it_back_cancels_it(self):
        record = self._absent_day()

        self._decide(self.day, 'mission', reason="At the supplier in Obour\nall day")

        self.assertEqual((record.state, record.deduction_days), ('mission', 0.0))
        mission = self.Mission.search([('hr_decision_day_id', '=', record.id)])
        self.assertEqual(mission.state, 'recorded')
        self.assertEqual(mission.mission_type, 'full')
        self.assertEqual(mission.destination, "At the supplier in Obour")
        self.assertEqual(mission.recorded_by, self.hr)
        self.assertEqual(record.mission_id, mission)
        self.assertEqual(record.auto_state, 'absent',
                         "the system's own result reads past the errand the decision recorded")
        with self.assertRaises(UserError):
            mission.with_user(self.hr).action_cancel()

        record.with_user(self.hr).action_hr_decision_revert()

        self.assertEqual(mission.state, 'cancelled')
        self.assertEqual((record.state, record.deduction_days), ('absent', 1.5))

    # ------------------------------------------------------------------ the forgotten-punch ladder

    def test_a_forgotten_punch_decided_by_hand_takes_its_place_on_the_ladder(self):
        """a forgotten punch HR decides is on the normal ladder -- a warning,
        then a quarter day, then half a day from the third in the month."""
        self._rostered('2026-08-03', '2026-08-04', '2026-08-05')
        self._scan('2026-08-03')
        self._scan('2026-08-05')
        self._evaluate()
        self.assertEqual(self._on('2026-08-03').state, 'warning')
        self.assertEqual(self._on('2026-08-04').state, 'absent')
        self.assertEqual(self._on('2026-08-05').deduction_days, 0.25)

        self._decide('2026-08-04', 'forgotten')

        decided, after = self._on('2026-08-04'), self._on('2026-08-05')
        self.assertTrue(decided.missing_punch)
        self.assertEqual((decided.violation_sequence, decided.state, decided.deduction_days),
                         (2, 'deduction', 0.25))
        self.assertEqual((after.violation_sequence, after.deduction_days), (3, 0.5),
                         "the day after counts the one HR decided")
        self.assertEqual(decided.ladder_step, "Forgotten punch no. 2, by HR: 0.25 day(s) deducted")
        self.assertEqual(decided.day_summary, "A forgotten punch, decided by HR")

        self._evaluate()
        self.assertEqual((decided.violation_sequence, decided.deduction_days), (2, 0.25))
        self.assertEqual(after.deduction_days, 0.5)

        decided.with_user(self.hr).action_hr_decision_revert()

        self.assertEqual(decided.state, 'absent')
        self.assertEqual((after.violation_sequence, after.deduction_days), (2, 0.25))

    # ------------------------------------------------------------------ a day to review

    def test_a_day_waiting_for_review_is_classified_as_absent(self):
        """-- a day the rules leave to HR is decided from the same box."""
        self.employee.sudo().hire_date = '2026-07-27'     # the terminal did not know them yet
        self._rostered(self.day)
        self._evaluate()
        record = self._day()
        self.assertEqual(record.state, 'review')

        self._decide(self.day, 'unexcused')

        self.assertEqual((record.state, record.deduction_days), ('absent', 1.5))
        self.assertEqual(record.auto_state, 'review')
        self._evaluate()
        self.assertEqual((record.state, record.deduction_days), ('absent', 1.5))

    def test_a_decided_day_stays_when_the_rules_would_drop_it(self):
        record = self._absent_day()
        self._decide(self.day, 'unexcused')

        self.employee.sudo().no_fingerprint_expected = True
        self._evaluate()

        self.assertTrue(record.exists(), "the decision holds until HR takes it back")
        self.assertEqual((record.state, record.deduction_days), ('absent', 1.5))
        self.assertFalse(record.auto_state)
        self.assertEqual(record.hr_system_result,
                         "Nothing to judge: the rules keep no day here")

    # ------------------------------------------------------------------ who, and when

    def test_only_hr_decides(self):
        self._absent_day()
        with self.assertRaises(UserError):
            self._decide(self.day, 'present', user=self.manager)
        with self.assertRaises(UserError):
            self._day().with_user(self.manager).action_open_hr_decision()
        self.assertEqual(self._day().state, 'absent')

    def test_nobody_decides_their_own_day(self):
        self._absent_day()
        self.employee.sudo().user_id = self.hr
        with self.assertRaises(UserError):
            self._decide(self.day, 'present')

    def test_a_reason_is_always_asked(self):
        self._absent_day()
        with self.assertRaises(UserError):
            self._decide(self.day, 'present', reason="   ")
        self.assertFalse(self._day().hr_decision)

    def test_a_closed_month_is_not_decided_nor_taken_back(self):
        record = self._absent_day()
        self._decide(self.day, 'present')
        close = self.env['retail.attendance.month.close'].create({
            'date_from': '2026-08-01', 'date_to': '2026-08-31', 'department_id': self.branch.id})
        close.sudo().write({'state': 'closed'})
        record.sudo().write({'close_id': close.id})

        with self.assertRaises(UserError):
            self._decide(self.day, 'unexcused')
        with self.assertRaises(UserError):
            record.with_user(self.hr).action_hr_decision_revert()
        self.assertEqual((record.hr_decision, record.state), ('present', 'ok'))

    def test_lateness_the_balance_covered_costs_no_pay_by_hand(self):
        """Whoever has balance left loses no pay for lateness."""
        record = self._absent_day()
        Wizard = self.env['retail.attendance.day.decision'].with_user(self.hr)
        record.write({'state': 'permission', 'deduction_days': 0.0})
        values = {'day_id': record.id, 'choice': 'deduction', 'reason': "Late"}
        self.assertTrue(record.date >= SPLIT_BALANCE_FROM or not Wizard.create(
            values).balance_covered, "an earlier month keeps the rule it had")
        # Ahead of today, whenever the suite runs: today already has a row of its own.
        record.date = date.today() + timedelta(days=2)
        with self.assertRaises(UserError):
            Wizard.create(values).action_save()
        self.assertFalse(record.hr_decision)

        self.assertFalse(Wizard.create(dict(values, choice='present')).not_for_lateness)
        Wizard.create(dict(values, not_for_lateness=True, reason="Half a day")).action_save()
        self.assertEqual((record.hr_decision, record.hr_decision_days), ('deduction', 0.5))

    # ------------------------------------------------------------------ the screens

    def test_the_dialog_decides_the_day(self):
        record = self._absent_day()
        action = record.with_user(self.hr).with_context(
            retail_decision='deduction').action_open_hr_decision()
        form = Form(self.env[action['res_model']].with_user(self.hr).with_context(
            **action['context']))
        self.assertEqual(form.choice, 'deduction')
        self.assertEqual(form.system_result, "Absent, 1.5 day(s) deducted")
        form.deduction_preset = '0.25'
        self.assertEqual(form.choice_note, "0.25 day(s) deducted by hand, not as a penalty.")
        form.reason = "Left two hours early without a word"
        form.save().action_save()

        self.assertEqual((record.state, record.deduction_days), ('deduction', 0.25))
        self.assertEqual(record.hr_decision_days, 0.25)

        action = record.with_user(self.hr).action_open_hr_decision()
        self.assertEqual(action['context']['default_reason'],
                         "Left two hours early without a word", "opened again on what it holds")
        self.assertEqual(action['context']['default_deduction_preset'], '0.25')

    def test_the_list_and_the_form_open_for_hr(self):
        self._absent_day()
        self._decide(self.day, 'present')
        mine = [('employee_id', '=', self.employee.id)]
        rows = self._open_list_as(self.hr, 'retail.attendance.day', mine,
                                  view=self.env.ref('ar_attendance.view_attendance_day_list'))
        self.assertEqual([row['hr_decision'] for row in rows['records']], ['present'])
        Day = self.env['retail.attendance.day']
        form_arch = Day.with_user(self.hr).get_views([(False, 'form')])['views']['form']['arch']
        self.assertIn('action_open_hr_decision', form_arch)
        self.assertIn('action_hr_decision_revert', form_arch)
        self.assertIn('final_banner', form_arch)
        decided = Day.with_user(self.hr).search(
            mine + [('hr_decision', '!=', False)])
        self.assertEqual(decided.mapped('hr_decision'), ['present'])
