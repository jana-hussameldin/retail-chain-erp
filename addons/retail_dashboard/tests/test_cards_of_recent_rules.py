"""The board after the rules of November and December 2026: each card counts what its rule says and
opens exactly the rows it counted."""
from datetime import date, datetime

from odoo.tests import new_test_user, tagged

from odoo.addons.ar_payroll.tests.test_payroll_end_to_end import PayrollCase

# A month ten years ahead: staging runs these on a copy of production.
FIRST, LAST = date(2036, 11, 21), date(2036, 12, 20)


def november(day):
    return date(2036, 11, day)


@tagged('post_install', '-at_install')
class TestCardsOfRecentRules(PayrollCase):

    def setUp(self):
        super().setUp()
        self.person = self._employee(wage=6000.0)
        self.filters = {'branch_ids': [self.branch.id], 'period': 'custom',
                        'date_from': str(FIRST), 'date_to': str(LAST)}

    def _overview(self, user=None):
        self.env.flush_all()
        Dashboard = self.env['retail.dashboard']
        return (Dashboard.with_user(user) if user else Dashboard)._retail_overview(self.filters)

    def _cards(self, user=None):
        return {card['key']: card for card in self._overview(user)['cards']}

    def _rows(self, card):
        return self.env[card['model']].search(card['domain'])

    def test_a_day_without_permission_is_apart_from_plain_absence(self):
        alone = self._day(self.person, november(24), 'absent', 1.0)
        self._day(self.person, november(26), 'ok')
        for day in (27, 28):
            self._day(self.person, november(day), 'absent', 1.0)

        cards = self._cards()

        self.assertEqual(cards['absent_days']['value'], 3)
        self.assertEqual(cards['absent_unexcused']['value'], 1)
        self.assertEqual(self._rows(cards['absent_unexcused']), alone)
        self.assertIn("2", cards['absent_days']['sub'])

    def test_telling_the_absences_apart_takes_no_more_queries_for_more_people(self):
        def queries():
            self.env.flush_all()
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            self.env['retail.dashboard']._unexcused_days(
                [('department_id', '=', self.branch.id), ('date', '>=', FIRST), ('date', '<=', LAST),
                 ('state', '=', 'absent')])
            return self.env.cr.sql_log_count - before

        self._day(self.person, november(24), 'absent', 1.0)
        queries()
        one = queries()
        for _number in range(8):
            self._day(self._employee(wage=6000.0), november(24), 'absent', 1.0)
        self.assertLessEqual(queries(), one)

    def test_time_not_worked_is_its_own_card_less_what_hr_waived(self):
        kept = self._day(self.person, november(24), 'ok')
        waived = self._day(self.person, november(25), 'ok')
        (kept | waived).write({'motammem_minutes': 40})
        self.env['retail.deduction.waiver'].sudo().create(
            {'day_id': waived.id, 'reason': "Board test."})

        card = self._cards()['motammem']

        self.assertEqual((card['value'], card['unit']), (40, 'minutes'))
        self.assertEqual(self._rows(card), kept)

    def test_the_penalties_are_apart_from_the_other_recorded_deductions(self):
        Charge = self.env['retail.salary.charge']
        for kind, amount in (('penalty', 100.0), ('other', 30.0), ('cashier_shortage', 5.0)):
            Charge.create({'employee_id': self.person.id, 'charge_type': 'deduction',
                           'reason_type': kind, 'reason': "Board test.", 'amount': amount,
                           'date': november(24), 'state': 'approved'})

        cards = self._cards()

        self.assertEqual(cards['deductions']['value'], 135.0)
        self.assertEqual(cards['penalties']['value'], 100.0)
        self.assertEqual(self._rows(cards['penalties']).mapped('reason_type'), ['penalty'])

    def test_a_split_rest_day_given_back_is_one_day(self):
        Attendance = self.env['hr.attendance'].sudo()
        records = Attendance.create([{
            'employee_id': self.person.id, 'check_in': datetime(2036, 11, 25, start),
            'check_out': datetime(2036, 11, 25, start + 3)} for start in (7, 12)])
        records.write({'retail_shift_day': november(25),
                       'retail_overtime_state': 'compensated'})

        card = self._cards()['rest_compensation']

        self.assertEqual(card['value'], 1)
        self.assertEqual(self._rows(card), records[0])

    def test_a_draft_payslip_below_zero_is_counted_and_a_sound_one_is_not(self):
        below = self._payslip(self.person, FIRST, LAST)
        self.env['retail.payslip.adjustment'].create({
            'payslip_id': below.id, 'kind': 'deduction', 'amount': 9000.0,
            'reason': "Board test: more than the month pays."})
        below.compute_sheet()
        self._payslip(self._employee(wage=6000.0), FIRST, LAST).compute_sheet()

        finance = new_test_user(self.env, login='rc_cards_payslips',
                                groups='base.group_user,ar_hr.group_finance_manager')
        for user in (None, finance):
            card = self._cards(user)['negative_payslips']
            self.assertEqual((card['value'], card['tone']), (1, 'alert'))
            self.assertEqual(self._rows(card), below)

    def test_a_team_leader_gets_neither_the_payslips_nor_the_map(self):
        manager = new_test_user(self.env, login='rc_cards_manager',
                                groups='base.group_user,ar_hr.group_team_leader')
        overview = self._overview(manager)
        self.assertNotIn('negative_payslips', {card['key'] for card in overview['cards']})
        self.assertFalse(overview['month_map'])
        # Finance reads the payslips and not the employees' contracts: its board still opens.
        finance = new_test_user(self.env, login='rc_cards_finance',
                                groups='base.group_user,ar_hr.group_finance_manager')
        self._cards(finance)
        hr = new_test_user(self.env, login='rc_cards_hr', groups='base.group_user,hr.group_hr_user')
        overview = self._overview(hr)
        self.assertIn('negative_payslips', {card['key'] for card in overview['cards']})
        self.assertTrue(overview['month_map'])

    def test_a_team_leader_counts_nobody_elses_people(self):
        """The new cards read as the viewer: another branch's absence is not in his figure."""
        self._day(self.person, november(24), 'absent', 1.0)
        manager = new_test_user(self.env, login='rc_cards_other',
                                groups='base.group_user,ar_hr.group_team_leader')
        cards = self._cards(manager)
        for key in ('absent_unexcused', 'motammem', 'rest_compensation'):
            self.assertEqual(cards.get(key, {'value': 0})['value'], 0, key)
