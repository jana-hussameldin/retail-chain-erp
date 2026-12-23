"""The monthly payroll run: the whole cycle, every payable person, and a name for everybody else.

The gap this closes is not arithmetic. It is that the only way to run a month was one payslip at
a time, and 136 of those is a thing nobody does twice.
"""
from datetime import date, timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestPayrollRun(PayrollCase):

    def setUp(self):
        super().setUp()
        self.Run = self.env['hr.payslip.run']
        self._close_attendance()

    def _run(self, **extra):
        values = {'date_start': MONTH_FROM, 'date_end': MONTH_TO,
                  'retail_department_ids': [(6, 0, self.branch.ids)]}
        values.update(extra)
        return self.Run.create(values)

    # ------------------------------------------------------------------ the period is a cycle

    def test_a_new_run_opens_on_the_whole_financial_month(self):
        """OCA defaults a batch to the calendar month. Every payslip inside it is then snapped to
        21-20, leaving a header that disagrees with its own lines."""
        with freeze_time('2026-09-10'):
            run = self.Run.create({})

        self.assertEqual((run.date_start, run.date_end), (MONTH_FROM, MONTH_TO))

    def test_a_new_run_is_on_the_one_structure_and_offers_branches_not_sections(self):
        """the run showed a structure to choose and, for branches, every
        section of every branch -- and not head office at all."""
        run = self.Run.create({})
        self.assertEqual(run.struct_id, self.env.ref('ar_payroll.structure_retail'))

        Department = self.env['hr.department']
        section = Department.create({'name': "Run Section", 'parent_id': self.branch.id})
        domain = run._fields['retail_department_ids'].domain(run)
        offered = Department.search(domain)
        self.assertIn(self.env.ref('hr.dep_administration'), offered)
        self.assertNotIn(section, offered)
        self.assertFalse(offered.filtered(lambda d: not d._retail_has_own_work_location()))

    def test_a_part_month_is_snapped_to_the_cycle_it_falls_in(self):
        run = self._run(date_start=date(2026, 9, 1), date_end=date(2026, 9, 10))

        self.assertEqual((run.date_start, run.date_end), (MONTH_FROM, MONTH_TO))

    def test_changing_the_period_afterwards_is_snapped_too(self):
        run = self._run()

        run.date_start = date(2026, 9, 5)

        self.assertEqual((run.date_start, run.date_end), (MONTH_FROM, MONTH_TO))

    # ------------------------------------------------------------------ generating

    def test_one_click_produces_a_payslip_for_every_payable_person(self):
        payable = [self._employee(wage=5200.0) for _ in range(3)]
        run = self._run()

        run.action_retail_generate()

        self.assertEqual(run.retail_payslip_count, 3)
        self.assertEqual(set(run.slip_ids.employee_id.ids), {e.id for e in payable})
        for payslip in run.slip_ids:
            self.assertEqual((payslip.date_from, payslip.date_to), (MONTH_FROM, MONTH_TO))
            self.assertTrue(payslip.line_ids, "the sheet is computed, not left empty")

    def test_somebody_who_cannot_be_paid_is_named_with_the_reason_not_dropped(self):
        """The 25 employees with no wage on file are the whole reason this panel exists: a run
        that silently produced 111 payslips would look complete."""
        self._employee(wage=5200.0)
        no_wage = self._employee(wage=0.0)
        run = self._run()

        run.action_retail_generate()

        self.assertEqual(run.retail_payslip_count, 1)
        self.assertIn(no_wage.name, run.retail_skipped_html)
        self.assertIn("no basic wage", run.retail_skipped_html)

    def test_somebody_hired_after_the_cycle_gets_no_payslip_of_it(self):
        """hired on the 23rd, a payslip of nothing, refused at confirm."""
        self._employee(wage=5200.0)
        self._employee(wage=6000.0, start=MONTH_TO + timedelta(days=3))
        run = self._run()

        run.action_retail_generate()

        self.assertEqual(run.retail_payslip_count, 1)

    def test_next_month_opens_the_draft_run_not_an_empty_closed_one(self):
        """opened a closed run of nothing, Generate hidden."""
        run = self._run()
        start = MONTH_TO + timedelta(days=1)
        Run = self.Run.sudo()
        existing = Run.search([('date_start', '=', start), ('company_id', '=', run.company_id.id)])
        end = existing[:1].date_end or run.company_id._retail_financial_month(start)[1]
        draft = existing.filtered(lambda r: r.state != 'close')[:1] or Run.create(
            {'date_start': start, 'date_end': end, 'company_id': run.company_id.id})
        Run.create({'date_start': start, 'date_end': end, 'company_id': run.company_id.id,
                    'state': 'close'})

        self.assertEqual(run._retail_neighbour_cycle(1)['res_id'], draft.id)

    def test_a_second_run_of_the_same_month_is_warned_about(self):
        """an empty closed run beside the real draft, and HR could not tell which was
        the month. Branches that do not meet may each have their own run."""
        run = self._run()
        other_branch = self.env['hr.department'].create({
            'name': "Payroll Other Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        same = self.Run.new({'date_start': MONTH_FROM, 'company_id': run.company_id.id,
                             'retail_department_ids': [(6, 0, self.branch.ids)]})
        apart = self.Run.new({'date_start': MONTH_FROM, 'company_id': run.company_id.id,
                              'retail_department_ids': [(6, 0, other_branch.ids)]})

        warning = same._onchange_retail_same_month()
        self.assertIn(run.name, warning['warning']['message'])
        self.assertFalse(apart._onchange_retail_same_month())

    def test_an_employee_with_no_insurance_decision_is_paid_as_not_insured(self):
        """optional until insurance starts. It used to leave them out."""
        undecided = self._employee(wage=5200.0)
        undecided.sudo().retail_insurance_status = False
        run = self._run()

        run.action_retail_generate()

        self.assertEqual(run.retail_payslip_count, 1)
        self.assertFalse(run.slip_ids.retail_insured)

    def test_insured_with_no_insurance_wage_is_left_out(self):
        unwaged = self._employee(wage=5200.0, insured=True)
        run = self._run()

        run.action_retail_generate()

        self.assertEqual(run.retail_payslip_count, 0)
        self.assertIn(unwaged.name, run.retail_skipped_html)
        self.assertIn("insurance wage", run.retail_skipped_html)

    def test_generating_twice_does_not_pay_anybody_twice(self):
        self._employee(wage=5200.0)
        run = self._run()
        run.action_retail_generate()

        run.action_retail_generate()

        self.assertEqual(run.retail_payslip_count, 1)
        self.assertIn("already has a payslip", run.retail_skipped_html)

    def test_a_payslip_made_outside_the_run_still_blocks_a_second_one(self):
        """Idempotence has to be about the cycle, not about this run's own rows."""
        employee = self._employee(wage=5200.0)
        self._payslip(employee)
        run = self._run()

        run.action_retail_generate()

        self.assertEqual(run.retail_payslip_count, 0)
        self.assertIn(employee.name, run.retail_skipped_html)

    def test_no_branch_chosen_covers_every_branch(self):
        self._employee(wage=5200.0)
        run = self.Run.create({'date_start': MONTH_FROM, 'date_end': MONTH_TO})

        run.action_retail_generate()

        self.assertGreaterEqual(run.retail_payslip_count, 1)

    def test_a_branch_with_nobody_in_it_says_so_instead_of_doing_nothing(self):
        empty = self.env['hr.department'].create({
            'name': "Empty Branch", 'parent_id': self.env.ref('ar_hr.branches_department').id})
        run = self._run(retail_department_ids=[(6, 0, empty.ids)])

        # Said in a notice, not a dialog.
        notice = run.action_retail_generate()
        self.assertEqual(notice['tag'], 'display_notification')
        self.assertEqual(notice['params']['type'], 'warning')
        self.assertFalse(run.slip_ids)

    def test_a_closed_run_refuses_to_generate(self):
        run = self._run()
        run.close_payslip_run()

        with self.assertRaises(UserError):
            run.action_retail_generate()

    # ------------------------------------------------------------------ who is in scope

    def _officer(self, companies, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'company_id': companies[0].id, 'company_ids': [(6, 0, companies.ids)],
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])]})

    def test_branch_companies_left_unticked_in_the_switcher_are_still_paid(self):
        """Every branch is its own company. A run opened with only the parent ticked searched
        that company alone: the branch employees were neither generated nor listed."""
        parent = self.env.company
        first = self.env['res.company'].create({'name': "Run Branch Co A", 'parent_id': parent.id})
        second = self.env['res.company'].create({'name': "Run Branch Co B", 'parent_id': parent.id})
        in_first, in_second = self._employee(wage=5200.0), self._employee(wage=5200.0)
        in_first.sudo().company_id = first
        in_second.sudo().company_id = second
        officer = self._officer(parent | first | second, 'rc_run_unticked')

        run = self.Run.with_user(officer).with_context(allowed_company_ids=parent.ids).create({
            'date_start': MONTH_FROM, 'date_end': MONTH_TO,
            'retail_department_ids': [(6, 0, self.branch.ids)]})
        run.action_retail_generate()

        slips = run.sudo().slip_ids
        self.assertEqual(slips.employee_id, in_first | in_second)
        self.assertEqual(set(slips.mapped('company_id').ids), {first.id, second.id})
        self.assertEqual(run.sudo().company_id, parent.root_id)

    def test_somebody_who_left_inside_the_cycle_is_left_to_the_settlement(self):
        """HR S3c had the run pay the final month of somebody archived through Departures on
        Saturday 5 September. The End-of-Service Settlement pays it (owner), and
        makes the final payslip itself: the run makes none and says why. Somebody who left before
        the cycle is still no gap to fill."""
        stayer = self._employee(wage=6000.0)
        leaver = self._employee(wage=6000.0)
        gone_before = self._employee(wage=5200.0)
        reason = self.env['hr.departure.reason'].search([], limit=1)
        self.env['retail.departure'].create({'line_ids': [
            (0, 0, {'employee_id': leaver.id, 'departure_date': date(2026, 9, 5),
                    'reason_id': reason.id}),
            (0, 0, {'employee_id': gone_before.id, 'departure_date': date(2026, 8, 10),
                    'reason_id': reason.id})]}).action_confirm()
        self.assertFalse(leaver.active)
        run = self._run()

        run.action_retail_generate()

        self.assertEqual(run.slip_ids.employee_id, stayer)
        self.assertIn(leaver.name, run.retail_skipped_html)
        self.assertIn("paid in the end-of-service settlement", run.retail_skipped_html)
        self.assertNotIn(gone_before.name, run.retail_skipped_html,
                         "somebody who left before the cycle is not a gap to fill")

    def test_a_branch_covers_its_sections_and_nothing_beside_it(self):
        section = self.env['hr.department'].create({'name': "Run Tills", 'parent_id': self.branch.id})
        # Closed with its section, as a branch is: a close keeps the shape the branch had when
        # it closed, so the one setUp made before the section existed does not hold it. On an
        # empty database the run met no other close and paid anyway; on a copy of production
        # it holds the branch back, rightly.
        self.env['retail.attendance.month.close'].sudo().search(
            [('department_id', '=', self.branch.id)]).unlink()
        self._close_attendance()
        sibling = self.env['hr.department'].create({
            'name': "Run Sibling Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        at_branch, in_section, next_door = (self._employee(wage=5200.0) for _ in range(3))
        in_section.department_id = section
        next_door.department_id = sibling
        run = self._run()

        run.action_retail_generate()

        self.assertEqual(run.slip_ids.employee_id, at_branch | in_section,
                         run.retail_skipped_html)
        self.assertNotIn(next_door.name, run.retail_skipped_html)

    # ------------------------------------------------------------------ confirming

    def test_confirm_all_pays_the_month_and_totals_it(self):
        """5,200 + 7,800 + a 5,200 with a 100 till shortage: NET 5,200 + 7,800 + 5,100."""
        self._employee(wage=5200.0)
        self._employee(wage=7800.0)
        short = self._employee(wage=5200.0)
        shortage = self.Charge.sudo().create({
            'employee_id': short.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.", 'amount': 100.0,
            'date': date(2026, 9, 1)})
        shortage.state = 'approved'
        run = self._run()
        run.action_retail_generate()

        run.action_retail_confirm_all()
        self.env.invalidate_all()

        self.assertEqual(run.retail_confirmed_count, 3)
        net_lines = run.slip_ids.line_ids.filtered(lambda line: line.code == 'NET')
        self.assertAlmostEqual(sum(net_lines.mapped('total')), 18100.0)
        self.assertAlmostEqual(run.retail_net_total, 18100.0)

    def test_a_cancelled_payslip_is_counted_apart_not_as_one_to_confirm(self):
        """October read "161 of 204" with every payslip confirmed, the other 43
        cancelled. A run whose live payslips are all confirmed reads all of them confirmed."""
        for _ in range(3):
            self._employee(wage=5200.0)
        run = self._run()
        run.action_retail_generate()
        run.slip_ids[0].action_payslip_cancel()

        run.action_retail_confirm_all()
        self.env.invalidate_all()

        self.assertEqual(
            (run.retail_confirmed_count, run.retail_payslip_count,
             run.retail_cancelled_count), (2, 2, 1))

    def test_confirm_all_confirms_each_payslip_on_its_own_prefetch(self):
        """iterated out of the whole run, every field a confirm invalidated was read
        again for all 152 payslips, once per payslip: 7.2 s each instead of 0.27, and November's
        Confirm All took 15 minutes, past the 10 a request is given."""
        for _ in range(3):
            self._employee(wage=5200.0)
        run = self._run()
        run.action_retail_generate()
        Payslip = type(self.env['hr.payslip'])
        original = Payslip.action_payslip_done
        prefetched = []

        def recording(payslip):
            prefetched.append(tuple(payslip._prefetch_ids))
            return original(payslip)

        with patch.object(Payslip, 'action_payslip_done', recording):
            run.action_retail_confirm_all()

        self.assertEqual(sorted(prefetched), sorted((slip.id,) for slip in run.slip_ids))
        self.assertEqual(run.retail_confirmed_count, 3)

    def test_one_refusal_does_not_stop_the_rest_of_the_branch_being_paid(self):
        """All-or-nothing would mean one person's missing paperwork holds up 135 people."""
        for _ in range(3):
            self._employee(wage=5200.0)
        run = self._run()
        run.action_retail_generate()
        self.assertEqual(run.retail_payslip_count, 3)
        # Break one AFTER its payslip exists, so it refuses at confirm time rather than at
        # generate time.
        broken = run.slip_ids[0]
        # Insured with no insurance wage anywhere: the one employee-level gap left that
        # can appear after the payslip exists.
        broken.employee_id.sudo().retail_insurance_status = 'insured'

        run.action_retail_confirm_all()

        self.assertEqual(run.retail_confirmed_count, 2, "one refusal stopped the others")
        # 'verify', not 'draft': the run computed every sheet when it generated them, and
        # OCA's compute_sheet moves a payslip to 'verify'. The refusal rolls back what the
        # confirm attempt did, which never included that.
        self.assertEqual(broken.state, 'verify')
        self.assertIn(broken.employee_id.name, run.retail_skipped_html)

    def test_a_run_is_named_for_the_month_it_ends_in(self):
        """21 September to 20 October is October's payroll."""
        Run = self.env['hr.payslip.run'].with_context(lang='en_US')
        run = Run.create({'date_start': '2026-09-25'})
        self.assertEqual((str(run.date_start), str(run.date_end)), ('2026-09-21', '2026-10-20'))
        self.assertEqual(run.name, "Payroll October 2026")

    def test_the_panel_says_what_the_button_did(self):
        """Confirm All used to report after sending the
        whole month to the General Manager."""
        run = self._run()
        employee = self._employee(wage=5200.0)
        cases = (('generate', "3 payslip(s) created.", "were left out"),
                 ('confirm', "3 payslip(s) confirmed.", "could not be confirmed"),
                 # Sent for HR's approval, the General Manager's before.
                 ('send', "3 payslip(s) sent for approval.", "could not be sent"))
        for step, done, left in cases:
            with self.subTest(step=step):
                html = run.with_context(lang='en_US')._retail_skipped_html(
                    [(employee, "why")], 3, step=step)
                self.assertIn(done, html)
                self.assertIn(left, html)
                if step != 'generate':
                    self.assertNotIn("created", html)

    def test_confirming_an_already_confirmed_run_says_so(self):
        self._employee(wage=5200.0)
        run = self._run()
        run.action_retail_generate()
        run.action_retail_confirm_all()
        confirmed = run.slip_ids.filtered(lambda s: s.state == 'done')

        notice = run.action_retail_confirm_all()
        self.assertEqual(notice['tag'], 'display_notification')
        self.assertEqual(run.slip_ids.filtered(lambda s: s.state == 'done'), confirmed,
                         "a second press changes nothing")

    # ------------------------------------------------------------------ moving between months

    def test_previous_and_next_month_open_that_cycle_creating_it_if_needed(self):
        run = self._run()

        action = run.action_retail_previous_cycle()
        previous = self.Run.browse(action['res_id'])

        self.assertEqual(previous.date_end, MONTH_FROM - self._one_day())
        back = self.Run.browse(previous.action_retail_next_cycle()['res_id'])
        self.assertEqual(back, run, "coming back lands on the run that already exists")

    @staticmethod
    def _one_day():
        from datetime import timedelta
        return timedelta(days=1)

    def test_a_name_with_an_ampersand_does_not_break_the_panel(self):
        """The panel is sanitize=False HTML and an employee name is free text somebody typed."""
        awkward = self._employee(wage=0.0)
        awkward.sudo().name = "Ali & <b>Sons</b>"
        run = self._run()

        run.action_retail_generate()

        self.assertIn("Ali &amp; &lt;b&gt;Sons&lt;/b&gt;", run.retail_skipped_html)
        self.assertNotIn("<b>Sons</b>", run.retail_skipped_html)

    def test_a_refused_payslip_reads_the_same_from_cache_and_from_the_database(self):
        """Odoo's savepoint rolls the database back and leaves the ORM cache alone, so the
        thing worth asserting is that what the screen shows after a refusal is what the row
        actually holds -- whatever that value is.

        It is 'verify' rather than 'draft', because the run computes every sheet when it
        generates them and OCA's compute_sheet moves a payslip to 'verify'. That happened
        outside the confirm savepoint, so the refusal does not undo it.
        """
        self._employee(wage=5200.0)
        run = self._run()
        run.action_retail_generate()
        payslip = run.slip_ids[0]
        payslip.employee_id.sudo().retail_insurance_status = 'insured'

        run.action_retail_confirm_all()
        from_cache = payslip.state
        self.env.invalidate_all()

        self.assertEqual(from_cache, payslip.state, "cache and database disagreed")
        self.assertNotIn(payslip.state, ('done', 'paid'), "a refused payslip was settled")

    # ------------------------------------------------------------------ at a glance

    def test_the_head_of_the_run_says_where_it_stands_and_what_it_comes_to(self):
        """the run's step, its totals and branches, and what to look at."""
        run = self._run()
        values = run._retail_cockpit_values()
        self.assertEqual(values['step'], 1)
        self.assertTrue(values['empty'])

        self._employee(wage=5200.0)
        run.action_retail_generate()
        values = run._retail_cockpit_values()
        self.assertEqual(values['step'], 2)
        self.assertEqual([row['count'] for row in values['branches']], [1])
        net = dict((key, amount) for key, _label, amount in values['kpis'])['net']
        figures = run.slip_ids._retail_report_figures()
        self.assertEqual(net.replace(',', ''), str(round(figures['net'])))
        self.assertIn('info', [kind for kind, _text in values['checks']],
                      "a payslip not confirmed yet is named before confirming")
        self.assertIn('o_rc_cockpit_steps', run.retail_cockpit_html)
