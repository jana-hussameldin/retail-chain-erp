"""What counts as unusual, and what does not."""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .common import DAY, RetailInsightsCase


@tagged('post_install', '-at_install')
class TestAnomalies(RetailInsightsCase):

    def test_a_branch_whose_scans_fall_is_flagged_against_its_own_weekday(self):
        falling = self._branch("Insight Falling")
        steady = self._branch("Insight Steady")
        falling_device = self._device(department=falling, serial_number='INSFALL01')
        steady_device = self._device(department=steady, serial_number='INSSTDY01')
        for weeks_back in range(1, 5):
            day = DAY - timedelta(weeks=weeks_back)
            for n in range(25):
                self._punch(falling_device, 'F%s' % n, when=self._at(day, 7, n))
                self._punch(steady_device, 'S%s' % n, when=self._at(day, 7, n))
        for n in range(12):
            self._punch(falling_device, 'F%s' % n, when=self._at(DAY, 7, n))
        for n in range(24):
            self._punch(steady_device, 'S%s' % n, when=self._at(DAY, 7, n))

        found = {values['department_id']: values for values in self._detect('branch_punches')}
        self.assertIn(falling.id, found)
        self.assertEqual(found[falling.id]['value'], 12)
        self.assertEqual(found[falling.id]['baseline'], 25)
        self.assertEqual(found[falling.id]['severity'], 'watch')
        self.assertNotIn(steady.id, found, "24 of a usual 25 is an ordinary day")

    def test_a_terminal_that_stopped_sending_is_one_card_not_an_absence_jump(self):
        """Maryoutia read "0 scans" and "absences jumped to 10" as two
        problems. Nearly nothing from a branch that sends 25 is its terminal: one card that says
        so, and the absences it left behind are not news about the people."""
        branch = self._branch("Insight Unplugged")
        device = self._device(department=branch, serial_number='INSUNPLG1')
        for weeks_back in range(1, 5):
            for n in range(25):
                self._punch(device, 'U%s' % n,
                            when=self._at(DAY - timedelta(weeks=weeks_back), 7, n))
        self._punch(device, 'U0', when=self._at(DAY, 7))
        people = [self._employee("Insight Unplugged %s" % n, department_id=branch.id)
                  for n in range(6)]
        for person in people:
            self._day(person, DAY, state='absent')

        terminal = [v for v in self._detect('branch_terminal') if v['department_id'] == branch.id]
        self.assertEqual(len(terminal), 1)
        self.assertEqual((terminal[0]['value'], terminal[0]['severity']), (1, 'high'))
        self.assertFalse([v for v in self._detect('branch_punches')
                          if v['department_id'] == branch.id])
        self.assertFalse([v for v in self._detect('branch_absence')
                          if v['department_id'] == branch.id])

    def test_a_small_branch_is_not_flagged_for_a_small_fall(self):
        small = self._branch("Insight Small")
        device = self._device(department=small, serial_number='INSSMALL1')
        for weeks_back in range(1, 5):
            for n in range(10):
                self._punch(device, 'M%s' % n,
                            when=self._at(DAY - timedelta(weeks=weeks_back), 7, n))
        self._punch(device, 'M1', when=self._at(DAY, 7))
        self.assertFalse([v for v in self._detect('branch_punches')
                          if v['department_id'] == small.id])

    def test_absences_that_jump_are_flagged(self):
        branch = self._branch("Insight Absences")
        people = [self._employee("Insight Absent %s" % n, department_id=branch.id)
                  for n in range(5)]
        for person in people:
            self._day(person, DAY, state='absent')
        self._day(people[0], DAY - timedelta(days=3), state='absent')

        found = [v for v in self._detect('branch_absence') if v['department_id'] == branch.id]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['value'], 5)
        self.assertAlmostEqual(found[0]['baseline'], round(1 / 14, 1))

    def test_a_steady_check_in_that_moves_is_flagged_and_a_rotation_is_not(self):
        branch = self._branch("Insight Check-in")
        steady = self._employee("Insight Steady Person", department_id=branch.id)
        rotating = self._employee("Insight Rotating Person", department_id=branch.id)
        for n in range(1, 13):
            day = DAY - timedelta(days=n)
            self._day(steady, day, actual_check_in=self._at(day, 6, n % 5))
            self._day(rotating, day, actual_check_in=self._at(day, 6 if n % 2 else 14))
        self._day(steady, DAY, actual_check_in=self._at(DAY, 10))
        self._day(rotating, DAY, actual_check_in=self._at(DAY, 10))

        found = {v['employee_id']: v for v in self._detect('checkin_shift')}
        self.assertIn(steady.id, found)
        self.assertGreaterEqual(abs(found[steady.id]['value'] - found[steady.id]['baseline']), 230)
        self.assertNotIn(rotating.id, found, "somebody who rotates has no usual time to break")

    def test_a_check_in_that_follows_its_roster_is_not_flagged(self):
        branch = self._branch("Insight Roster")
        person = self._employee("Insight Roster Person", department_id=branch.id)
        for n in range(1, 13):
            day = DAY - timedelta(days=n)
            self._day(person, day, actual_check_in=self._at(day, 6),
                      expected_start=self._at(day, 6))
        self._day(person, DAY, actual_check_in=self._at(DAY, 14),
                  expected_start=self._at(DAY, 14))
        self.assertNotIn(person.id, [v['employee_id'] for v in self._detect('checkin_shift')])

    def test_a_terminal_that_went_quiet_is_flagged_and_one_never_heard_from_is_not(self):
        branch = self._branch("Insight Terminals")
        now = fields.Datetime.now()
        quiet = self._device(department=branch, serial_number='INSQUIET1')
        dead = self._device(department=branch, serial_number='INSDEAD01')
        never = self._device(department=branch, serial_number='INSNEVER1')
        quiet.last_seen = now - timedelta(hours=30)
        dead.last_seen = now - timedelta(hours=100)
        never.last_seen = False

        found = {v['device_id']: v for v in self._detect('terminal_silent')}
        self.assertEqual(found[quiet.id]['severity'], 'watch')
        self.assertEqual(found[dead.id]['severity'], 'high')
        self.assertNotIn(never.id, found)

    def test_every_kind_reads_as_a_sentence(self):
        branch = self._branch("Insight Notes")
        person = self._employee("Insight Note Person", department_id=branch.id)
        for kind, extra in (('branch_punches', {}), ('branch_terminal', {}),
                            ('branch_absence', {}), ('branch_late', {}),
                            ('checkin_shift', {'employee_id': person.id}),
                            ('terminal_silent', {})):
            row = self.Anomaly.create({'date': DAY, 'kind': kind, 'department_id': branch.id,
                                       'value': 600, 'baseline': 540, **extra})
            self.assertIn("Insight Notes", row.note, kind)
        self.assertIn("10:00", row.search([('kind', '=', 'checkin_shift'),
                                           ('employee_id', '=', person.id)]).note)
