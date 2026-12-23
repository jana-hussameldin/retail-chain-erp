"""«تصحيح صاحب البصمة».

The incident, as it happened at Al-Na'am: number 60112 is Ali's, HR linked it to Khaled by
mistake, and Ali's scans landed on Khaled from 11-10 -- two days of them paired into attendance on
Khaled, one parked in review -- until HR pointed the number at Ali. Pointing it moved nothing
already on Khaled, rightly, and nothing else could. These tests put the scans back, and check that
what has to stand in the way still does: a closed month, a decision on an attendance, a day waiting
for the General Manager, and a number that passed on as it should.

November in Cairo is UTC+2; the times below are the wall clock, converted by _at.
"""
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestOwnerCorrection(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.Punch = self.env['retail.attendance.punch']
        self.Day = self.env['retail.attendance.day']
        self.Enrolment = self.env['retail.device.enrolment']
        self.tz = self.Punch._pairing_settings()['tz']
        self.branch = self._department(name="Owner Fix Branch")
        self.device = self._device(department=self.branch, serial_number='OWNFIX0001')
        self.ali = self._employee(name="Ali Owner Fix", badge=False,
                                  department_id=self.branch.id)
        self.khaled = self._employee(name="Khaled Owner Fix", badge=False,
                                     department_id=self.branch.id)
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Owner Fix 09-17', 'code': 'OWNFIX_%s' % self.ali.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01'})
        Policy = self.env['retail.branch.policy']
        Policy.search([('department_id', '=', self.branch.id)]).unlink()
        Policy.create({'department_id': self.branch.id, 'shift_policy': 'roster'})
        Roster = self.env['retail.shift.roster']
        # Ali rostered all week; Khaled only on the 10th, the one day he scanned himself.
        for day in range(10, 15):
            Roster.create({'employee_id': self.ali.id, 'date': date(2026, 11, day),
                           'shift_type_id': self.shift.id})
        Roster.create({'employee_id': self.khaled.id, 'date': date(2026, 11, 10),
                       'shift_type_id': self.shift.id})

        self._enrol(self.device, 'K7', self.khaled)
        # The mistake: Ali's number, linked to Khaled.
        self.mistake = self._enrol(self.device, '60112', self.khaled)
        self.own = self._scan('K7', '2026-11-10', 9, 0) | self._scan('K7', '2026-11-10', 17, 0)
        self.wrong = (
            self._scan('60112', '2026-11-10', 9, 5) | self._scan('60112', '2026-11-10', 17, 10)
            | self._scan('60112', '2026-11-11', 8, 58) | self._scan('60112', '2026-11-11', 17, 5)
            | self._scan('60112', '2026-11-12', 9, 1) | self._scan('60112', '2026-11-12', 17, 2)
            | self._scan('60112', '2026-11-13', 9, 0)
            | self._scan('60112', '2026-11-14', 9, 0))
        self._pair()
        self._judge()

    # ------------------------------------------------------------------ helpers

    def _at(self, day, hour, minute=0):
        local = datetime.combine(date.fromisoformat(day), time(hour, minute), tzinfo=self.tz)
        return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

    def _scan(self, number, day, hour, minute=0, device=None):
        return self._punch(device or self.device, number, when=self._at(day, hour, minute))

    def _people(self):
        return self.ali | self.khaled

    def _pair(self, employees=None):
        employees = employees or self._people()
        self.Punch._cron_build_attendances(employee_ids=employees.ids,
                                           employees_per_run=len(employees))

    def _judge(self):
        self.Day._cron_build_days(employee_ids=self._people().ids, date_from='2026-11-09',
                                  date_to='2026-11-16')

    def _days(self, employee, *days):
        return self.Day.search([('employee_id', '=', employee.id),
                                ('date', 'in', [date(2026, 11, d) for d in days])])

    def _attendances(self, employee):
        return self.env['hr.attendance'].search([('employee_id', '=', employee.id)])

    def _hr_fixes_the_number(self):
        """What HR did on 11-14: the number pointed at Ali, and his next scan went to him."""
        self.mistake.write({'employee_id': self.ali.id})
        late = self._scan('60112', '2026-11-14', 17, 0)
        self._pair()
        return late

    # ------------------------------------------------------------------ the incident

    def test_the_al_naam_mistake_goes_back_to_the_right_person(self):
        self.assertEqual(self.wrong.employee_id, self.khaled)
        self.assertEqual(len(self._attendances(self.khaled)), 4,
                         "the two days paired on Khaled, and the 10th twice, interleaved with "
                         "his own scans")
        self.assertEqual(self.wrong.filtered(lambda p: p.state == 'review').mapped(
            lambda p: p.punch_time.date()), [date(2026, 11, 13), date(2026, 11, 14)])
        self.assertEqual(len(self._days(self.khaled, 11, 12, 13, 14)), 4)

        late = self._hr_fixes_the_number()
        self.assertEqual(late.employee_id, self.ali)
        self.assertEqual(self.wrong.employee_id, self.khaled,
                         "re-pointing the number moves nothing already on somebody")

        result = self.mistake._retail_correct_owner(date(2026, 11, 10))

        self.assertEqual(result['scans'], 8)
        self.assertEqual(result['attendances_unwound'], 4)
        self.assertEqual(result['from_employee_ids'], self.khaled.ids)
        self.assertEqual(result['days_removed'], 4)
        self.assertTrue(result['days_rebuilt'])
        self.assertEqual(self.wrong.employee_id, self.ali)

        # Ali: the week paired on him, the 13th's lone scan back in review, the 14th's two halves
        # -- one moved, one his since HR's fix -- together at last.
        ali_attendances = self._attendances(self.ali)
        self.assertEqual(sorted(a.retail_shift_day.day for a in ali_attendances),
                         [10, 11, 12, 14])
        fourteenth = self.wrong.filtered(lambda p: p.punch_time.date() == date(2026, 11, 14))
        self.assertTrue(late.attendance_id)
        self.assertEqual(late.attendance_id, fourteenth.attendance_id)
        thirteenth = self.wrong.filtered(lambda p: p.punch_time.date() == date(2026, 11, 13))
        self.assertEqual(thirteenth.state, 'review')
        ali_days = self._days(self.ali, 10, 11, 12, 13, 14)
        self.assertEqual(len(ali_days), 5)
        self.assertNotIn('absent', ali_days.mapped('state'))
        self.assertTrue(all(self._days(self.ali, d).attendance_ids for d in (10, 11, 12, 14)))

        # Khaled: his own two scans of the 10th, released from the pairs they were caught in,
        # paired together on him; the days only Ali's scans made are gone.
        khaled_attendances = self._attendances(self.khaled)
        self.assertEqual(len(khaled_attendances), 1)
        self.assertEqual(self.own.attendance_id, khaled_attendances)
        self.assertEqual(self.own.employee_id, self.khaled)
        self.assertEqual((khaled_attendances.check_in, khaled_attendances.check_out),
                         (self._at('2026-11-10', 9), self._at('2026-11-10', 17)))
        self.assertEqual(self._days(self.khaled, 10).attendance_ids, khaled_attendances)
        self.assertFalse(self._days(self.khaled, 11, 12, 13, 14))

        # The daily check in / out follows the scans.
        Daily = self.env['ar.daily.attendance']
        self.assertFalse(Daily.search([('employee_id', '=', self.khaled.id),
                                       ('date', '>=', '2026-11-11'),
                                       ('date', '<=', '2026-11-14')]))
        self.assertEqual(len(Daily.search([('employee_id', '=', self.ali.id),
                                           ('date', '>=', '2026-11-10'),
                                           ('date', '<=', '2026-11-14')])), 5)
        self.assertEqual(Daily.search([('employee_id', '=', self.khaled.id),
                                       ('date', '=', '2026-11-10')]).punch_count, 2)

        # Both files say who moved what.
        self.assertIn("moved 8 scans of number 60112", self.ali.message_ids[0].body)
        self.assertIn("Ali Owner Fix", self.khaled.message_ids[0].body)

        # Run again, nothing is left to move.
        self.assertEqual(self.mistake._retail_correct_owner(date(2026, 11, 10))['scans'], 0)

    def test_nothing_before_the_first_day_moves(self):
        self._hr_fixes_the_number()

        result = self.mistake._retail_correct_owner(date(2026, 11, 12), date(2026, 11, 13))

        self.assertEqual(result['scans'], 3)
        moved = self.wrong.filtered(lambda p: p.employee_id == self.ali)
        self.assertEqual(sorted({p.punch_time.date().day for p in moved}), [12, 13])
        self.assertEqual(len(self._attendances(self.khaled).filtered(
            lambda a: a.retail_shift_day in (date(2026, 11, 10), date(2026, 11, 11)))), 3,
            "the 10th and the 11th stay as they were")

    # ------------------------------------------------------------------ what stands in the way

    def _assert_nothing_moved(self, attendances):
        self.assertEqual(self.wrong.employee_id, self.khaled)
        self.assertEqual(len(attendances.exists()), len(attendances))

    def test_a_closed_month_refuses_and_moves_nothing(self):
        self._hr_fixes_the_number()
        attendances = self._attendances(self.khaled)
        close = self.env['retail.attendance.month.close'].create({
            'date_from': '2026-10-21', 'date_to': '2026-11-20',
            'department_id': self.branch.id})
        close.sudo().write({'state': 'closed'})
        self.Day.sudo().search([('employee_id', 'in', self._people().ids),
                                ('date', '>=', '2026-10-21'),
                                ('date', '<=', '2026-11-20')]).write({'close_id': close.id})

        with self.assertRaises(UserError) as caught:
            self.mistake._retail_correct_owner(date(2026, 11, 10))

        self.assertIn("closed", str(caught.exception))
        self._assert_nothing_moved(attendances)

    def test_an_attendance_confirmed_by_hand_refuses_and_moves_nothing(self):
        self._hr_fixes_the_number()
        attendances = self._attendances(self.khaled)
        confirmed = attendances.filtered(
            lambda a: a.retail_shift_day == date(2026, 11, 11))
        confirmed.sudo().write({'retail_manually_confirmed': True})

        with self.assertRaises(UserError) as caught:
            self.mistake._retail_correct_owner(date(2026, 11, 10))

        self.assertIn("Khaled Owner Fix", str(caught.exception))
        self.assertIn("2026-11-11", str(caught.exception))
        self._assert_nothing_moved(attendances)
        self.assertTrue(confirmed.retail_manually_confirmed)

    def test_a_scan_waiting_for_approval_refuses(self):
        self._hr_fixes_the_number()
        parked = self.wrong.filtered(lambda p: p.punch_time.date() == date(2026, 11, 13))
        self.env['retail.manual.attendance.request'].sudo().create({
            'employee_id': self.khaled.id, 'punch_ids': [(6, 0, parked.ids)],
            'shift_day': date(2026, 11, 13), 'check_in': self._at('2026-11-13', 9),
            'check_out': self._at('2026-11-13', 17), 'note': "Forgot to scan out"})

        with self.assertRaises(UserError) as caught:
            self.mistake._retail_correct_owner(date(2026, 11, 10))

        # HR confirms such a request now, not the General Manager (HR approves its own work).
        self.assertIn("waiting for approval", str(caught.exception))
        self.assertEqual(self.wrong.employee_id, self.khaled)

    # ------------------------------------------------------------------ the rule it leaves alone

    def test_a_plain_enrolment_write_moves_nothing_already_matched(self):
        """A number passed to a new hire leaves the old owner's scans with him (the enrolment's
        own rule, and an employee's 222 scans of number 21 in 2026-09): unchanged by this."""
        before = {scan.id: (scan.employee_id, scan.state, scan.attendance_id)
                  for scan in self.wrong}

        self.mistake.write({'employee_id': self.ali.id})

        self.assertEqual({scan.id: (scan.employee_id, scan.state, scan.attendance_id)
                          for scan in self.wrong}, before)

    def test_a_number_passed_on_rightly_keeps_its_earlier_holders_scans(self):
        """Carla held 'L5' and left; it went to Khaled by mistake when it was Ali's. The first day
        the wizard offers is where the mistake starts, not Carla's first scan, and correcting from
        it leaves Carla's scans hers."""
        carla = self._employee(name="Carla Owner Fix", badge=False, department_id=self.branch.id)
        enrolment = self._enrol(self.device, 'L5', carla)
        carlas = self._scan('L5', '2026-11-02', 9) | self._scan('L5', '2026-11-02', 17)
        enrolment.write({'employee_id': self.khaled.id})
        mistaken = self._scan('L5', '2026-11-06', 9) | self._scan('L5', '2026-11-06', 17)
        enrolment.write({'employee_id': self.ali.id})
        self.assertEqual(carlas.employee_id, carla)

        wizard = Form(self.env['retail.punch.owner.wizard'].with_context(
            **enrolment.action_open_owner_correction()['context']))
        self.assertEqual(wizard.employee_id, self.ali)
        self.assertEqual(wizard.date_from, date(2026, 11, 6))
        self.assertFalse(wizard.enrolment_elsewhere)
        self.assertEqual(wizard.preview_scan_count, 2)
        wizard.save().action_confirm()

        self.assertEqual(mistaken.employee_id, self.ali)
        self.assertEqual(carlas.employee_id, carla, "the earlier holder's scans stay hers")

    def test_a_past_stretch_leaves_the_number_with_whoever_holds_it_now(self):
        """The stretch 11-06 to 11-08 was Ali's, and the number has rightly passed to Dina since:
        with an until date the wizard does not take the number from her, and her scans stay."""
        dina = self._employee(name="Dina Owner Fix", badge=False, department_id=self.branch.id)
        enrolment = self._enrol(self.device, 'L6', self.khaled)
        mistaken = self._scan('L6', '2026-11-06', 9) | self._scan('L6', '2026-11-06', 17)
        enrolment.write({'employee_id': dina.id})
        dinas = self._scan('L6', '2026-11-09', 9) | self._scan('L6', '2026-11-09', 17)

        wizard = Form(self.env['retail.punch.owner.wizard'].with_context(
            default_device_id=self.device.id, default_device_user_id='L6'))
        wizard.employee_id = self.ali
        wizard.date_from = date(2026, 11, 6)
        wizard.date_to = date(2026, 11, 8)
        self.assertTrue(wizard.enrolment_elsewhere)
        self.assertFalse(wizard.repoint_enrolment, "a past stretch leaves the number as it is")
        self.assertEqual(wizard.preview_scan_count, 2)
        self.assertIn("Khaled Owner Fix", wizard.preview_from)
        wizard.save().action_confirm()

        self.assertEqual(mistaken.employee_id, self.ali)
        self.assertEqual(dinas.employee_id, dina)
        self.assertEqual(enrolment.employee_id, dina)

    # ------------------------------------------------------------------ the screens

    def test_the_wizard_from_a_scan_shows_what_it_does_and_repoints_the_number(self):
        scan = self.wrong[0]
        action = scan.action_open_owner_correction()
        self.assertFalse(action['context']['default_employee_id'],
                         "while the number still names this scan's owner, HR chooses")

        wizard = Form(self.env['retail.punch.owner.wizard'].with_context(
            **action['context']))
        wizard.employee_id = self.ali
        self.assertEqual(wizard.date_from, date(2026, 11, 10))
        self.assertEqual(wizard.preview_scan_count, 8)
        self.assertEqual(wizard.preview_attendance_count, 4)
        self.assertIn("Khaled Owner Fix (8)", wizard.preview_from)
        self.assertIn("13/11/2026", wizard.preview_emptied)
        self.assertNotIn("10/11/2026", wizard.preview_emptied,
                         "Khaled keeps his own scans of the 10th")
        self.assertFalse(wizard.preview_refusal)
        self.assertTrue(wizard.enrolment_elsewhere)
        self.assertTrue(wizard.repoint_enrolment)
        wizard.save().action_confirm()

        self.assertEqual(self.mistake.employee_id, self.ali)
        self.assertEqual(self.wrong.employee_id, self.ali)
        self.assertEqual(self._scan('60112', '2026-11-15', 9).employee_id, self.ali)

    def test_the_wizard_shows_a_refusal_before_anybody_presses(self):
        self._hr_fixes_the_number()
        self._attendances(self.khaled).filtered(
            lambda a: a.retail_shift_day == date(2026, 11, 12)).sudo().write(
            {'retail_manually_confirmed': True})

        wizard = Form(self.env['retail.punch.owner.wizard'].with_context(
            **self.mistake.action_open_owner_correction()['context']))

        self.assertIn("2026-11-12", wizard.preview_refusal)

    def test_the_split_numbers_list_shows_both_people_until_corrected(self):
        self._hr_fixes_the_number()
        Split = self.env['retail.split.number']
        rows = Split.search([('device_id', '=', self.device.id),
                             ('device_user_id', '=', '60112')])
        self.assertEqual({(row.employee_id, row.punch_count, row.enrolled_now) for row in rows},
                         {(self.khaled, 8, False), (self.ali, 1, True)})
        self.assertEqual(rows.enrolled_employee_id, self.ali)
        self.assertEqual(
            rows[0].action_open_owner_correction()['context']['default_employee_id'],
            self.ali.id)
        self.assertFalse(Split.search([('device_id', '=', self.device.id),
                                       ('device_user_id', '=', 'K7')]),
                         "a number on one person is not listed")

        self.mistake._retail_correct_owner(date(2026, 11, 10))
        Split.invalidate_model()

        self.assertFalse(Split.search([('device_id', '=', self.device.id),
                                       ('device_user_id', '=', '60112')]))

    def test_only_hr_moves_scans(self):
        self._hr_fixes_the_number()
        wizard = self.env['retail.punch.owner.wizard'].create({
            'device_id': self.device.id, 'device_user_id': '60112',
            'employee_id': self.ali.id, 'date_from': date(2026, 11, 10)})
        stranger = self._user_in('base.group_user', 'owner.fix.stranger')

        # The refusal itself, not any error: an AccessError is a UserError too, and would pass.
        with self.assertRaises(UserError) as caught:
            wizard.with_user(stranger).action_confirm()
        self.assertNotIsInstance(caught.exception, AccessError)
        self.assertEqual(str(caught.exception),
                         "Only HR corrects who a number's scans belong to.")
        self.assertEqual(self.wrong.employee_id, self.khaled)

    def _wizard_as(self, user):
        return self.env['retail.punch.owner.wizard'].with_user(user).create({
            'device_id': self.device.id, 'device_user_id': '60112',
            'employee_id': self.ali.id, 'date_from': date(2026, 11, 10)})

    def test_somebody_who_only_watches_moves_nothing(self):
        """HR's group held to read, by the owner or the CCO, decides nothing of HR's
        (res.users._retail_decides_hr_work)."""
        if not self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False):
            self.skipTest("retail_dashboard is not installed")
        self._hr_fixes_the_number()
        watcher = self._user_in('hr.group_hr_user', 'owner.fix.watcher')
        watcher.group_ids = [(4, self.env.ref('retail_dashboard.group_watch_only').id)]
        wizard = self._wizard_as(watcher)

        with self.assertRaises(UserError) as caught:
            wizard.action_confirm()
        self.assertEqual(str(caught.exception),
                         "Only HR corrects who a number's scans belong to.")
        self.assertEqual(self.wrong.employee_id, self.khaled)

    def test_nobody_moves_scans_onto_or_off_their_own_file(self):
        """Moving the scans decides the days of both people, and nobody decides their own."""
        self._hr_fixes_the_number()
        for person in (self.ali, self.khaled):
            with self.subTest(person=person.name):
                officer = self._user_in('hr.group_hr_user', 'owner.fix.own.%s' % person.id)
                person.user_id = officer
                wizard = self._wizard_as(officer)
                self.assertIn("your own attendance", wizard.preview_refusal)
                with self.assertRaises(UserError) as caught:
                    wizard.action_confirm()
                self.assertIn("another HR officer", str(caught.exception))
                self.assertEqual(self.wrong.employee_id, self.khaled)
                person.user_id = False

    def test_another_hr_officer_moves_them(self):
        self._hr_fixes_the_number()
        officer = self._user_in('hr.group_hr_user', 'owner.fix.officer')
        wizard = self._wizard_as(officer)
        self.assertFalse(wizard.preview_refusal)

        wizard.action_confirm()

        self.assertEqual(self.wrong.employee_id, self.ali)

    def test_a_day_hr_decided_refuses_until_the_decision_is_taken_back(self):
        """HR's decision holds through every rebuild: the old owner's emptied day would be removed
        with it, and the new owner's would keep overriding his scans. Shown before anybody
        presses, and nothing moves."""
        self._hr_fixes_the_number()
        for person, day in ((self.khaled, 13), (self.ali, 12)):
            with self.subTest(person=person.name):
                decided = self._days(person, day)
                if not decided:
                    decided = self.Day.create({'employee_id': person.id,
                                               'date': date(2026, 11, day), 'state': 'review'})
                decided.sudo().write({'hr_decision': 'unexcused', 'hr_decision_reason': "Absent",
                                      'hr_decision_by': self.env.uid})
                wizard = Form(self.env['retail.punch.owner.wizard'].with_context(
                    **self.mistake.action_open_owner_correction()['context']))
                self.assertIn("HR's decision", wizard.preview_refusal)
                with self.assertRaises(UserError):
                    self.mistake._retail_correct_owner(date(2026, 11, 10))
                self.assertEqual(self.wrong.employee_id, self.khaled)
                self.assertEqual(decided.hr_decision, 'unexcused')
                decided.sudo().write({'hr_decision': False})

    def test_the_right_persons_own_pairs_around_the_scans_are_paired_again(self):
        """Ali's 17:00 of the 14th, his first scan once HR fixed the number, met nothing of his
        that morning -- his 09:00 was still on Khaled -- and the engine paired it with whatever
        came next. Left standing, that pair kept the moved 09:00 alone, in review."""
        late = self._hr_fixes_the_number()
        next_morning = self._scan('60112', '2026-11-15', 6, 30)
        self._pair()
        # The pair as the engine made it on the live data, from his scans alone.
        (late | next_morning).write({'attendance_id': False, 'state': 'matched'})
        self.env['hr.attendance'].search([('employee_id', '=', self.ali.id)]).unlink()
        guessed = self.env['hr.attendance'].create({
            'employee_id': self.ali.id, 'check_in': late.punch_time,
            'check_out': next_morning.punch_time})
        (late | next_morning).write({'attendance_id': guessed.id, 'state': 'processed'})

        result = self.mistake._retail_correct_owner(date(2026, 11, 10))

        self.assertFalse(guessed.exists(), "the pair made without the moved scans is undone")
        self.assertGreaterEqual(result['attendances_unwound'], 5)
        fourteenth = self.wrong.filtered(lambda p: p.punch_time.date() == date(2026, 11, 14))
        self.assertTrue(late.attendance_id)
        self.assertEqual(late.attendance_id, fourteenth.attendance_id,
                         "the moved 09:00 and Ali's own 17:00 make the 14th")
        self.assertNotEqual(next_morning.attendance_id, late.attendance_id)
