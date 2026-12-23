from datetime import date, datetime as date_time
from itertools import count

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestSalaryCharge(TransactionCase):
    """The branch records, HR approves; the cap and the outstanding-advance rule refuse with a
    reason."""

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Charge Branch")
        self.other_branch = self._department("Other Charge Branch")
        self.structure = self.env.ref('ar_payroll.structure_retail')

        self.employee = self._employee(department_id=self.branch.id, wage=10000.0)
        self.accountant_employee = self._employee(department_id=self.branch.id)
        self.accountant = self._user_in(
            'ar_payroll.group_branch_accountant', 'branch.accountant')
        self.accountant_employee.user_id = self.accountant

        self.hr_manager = self._user_in('hr.group_hr_manager', 'charge.hr')
        # The General Manager closes the month; HR only asks.
        self.gm = self._user_in('ar_hr.group_ceo', 'charge.gm')
        self.hr_officer = self._user_in('hr.group_hr_user', 'charge.hr.officer')
        self.finance = self._user_in('ar_hr.group_finance_manager', 'charge.finance')
        self.gm = self._user_in('ar_hr.group_ceo', 'charge.gm')

    # ------------------------------------------------------------------ fixtures

    def _department(self, name):
        return self.env['hr.department'].create(
            {'name': name, 'parent_id': self.branches_root.id})

    def _employee(self, wage=0.0, **values):
        n = next(_SERIAL)
        employee = self.env['hr.employee'].create({
            'retail_insurance_status': 'uninsured',
            'name': "Charged %s" % n,
            'private_phone': '01012345678',
            'identification_id': '29801029%06d' % n,
            **values,
        })
        if wage:
            employee.sudo().write({
                'wage': wage,
                'contract_date_start': date(2024, 1, 1),
                'struct_id': self.structure.id,
            })
        return employee

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': "%s.%s" % (login, next(_SERIAL)),
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref(group).id])],
        })

    def _approved(self, charge):
        """Submitted by the branch accountant and approved by HR: the ordinary path."""
        charge.with_user(self.accountant).action_confirm()
        charge.with_user(self.hr_officer).action_approve_hr()
        return charge

    def _charge(self, **values):
        return self.env['retail.salary.charge'].create({
            'employee_id': self.employee.id,
            'charge_type': 'deduction',
            'reason_type': 'cashier_shortage',
            'reason': "Till short at closing.",
            'amount': 250.0,
            'date': date(2026, 8, 10),
            **values,
        })

    # ------------------------------------------------------------------ who may record

    def test_the_accountant_does_not_see_the_wage_behind_the_cap(self):
        accountant = self.accountant
        Charge = self.env['retail.salary.charge'].with_user(accountant)
        for field_name in ('cap_amount', 'disciplinary_room_left'):
            self.assertFalse(Charge._has_field_access(Charge._fields[field_name], 'read'),
                             "%s is a share of the wage" % field_name)
        Version = self.env['hr.version'].with_user(accountant)
        for field_name in ('wage', 'retail_transport_allowance', 'retail_daily_rate',
                           'retail_insurance_wage', 'retail_bank_account_number',
                           'retail_payment_method'):
            self.assertFalse(Version._has_field_access(Version._fields[field_name], 'read'),
                             "%s is pay data" % field_name)

    def test_what_hr_enters_itself_takes_effect_at_once(self):
        charge = self._charge()
        charge.with_user(self.hr_officer).action_confirm()
        self.assertEqual(charge.state, 'approved')
        self.assertEqual(charge.approved_hr_by, self.hr_officer)

    # ------------------------------------------------------------------ the audit trail

    def test_every_charge_records_who_entered_it_and_when(self):
        charge = self.env['retail.salary.charge'].with_user(self.accountant).create({
            'employee_id': self.employee.id,
            'charge_type': 'deduction', 'reason_type': 'damaged_goods',
            'reason': "Broke a crate of eggs.", 'amount': 120.0, 'date': date(2026, 8, 11),
        })
        self.assertEqual(charge.recorded_by, self.accountant)
        self.assertTrue(charge.recorded_on)
        self.assertTrue(charge.message_ids, "the entry should leave a message in the log")

    def test_the_author_cannot_be_rewritten(self):
        """Supplied by the server, not by the caller: who entered a deduction is the first thing
        anybody asks about it."""
        charge = self._charge()
        original = charge.recorded_by
        charge.write({'recorded_by': self.hr_manager.id})
        self.assertEqual(charge.recorded_by, original)

    def test_an_author_cannot_be_forged_on_create_either(self):
        charge = self.env['retail.salary.charge'].with_user(self.accountant).create({
            'employee_id': self.employee.id, 'charge_type': 'deduction',
            'reason_type': 'other', 'reason': "x", 'amount': 10.0,
            'date': date(2026, 8, 12), 'recorded_by': self.hr_manager.id,
        })
        self.assertEqual(charge.recorded_by, self.accountant)

    # ------------------------------------------------------------------ the advance cap

    def test_an_advance_within_the_cap_needs_hr_alone(self):
        charge = self._charge(charge_type='advance', reason_type='advance',
                              reason="Advance on August.", amount=2000.0)
        self.assertEqual(charge.cap_amount, 2000.0, "20% of 10000")
        self.assertFalse(charge.above_cap)
        charge.with_user(self.accountant).action_confirm()
        self.assertEqual(charge.state, 'to_approve')
        charge.with_user(self.hr_officer).action_approve_hr()
        self.assertEqual(charge.state, 'approved')

    def test_an_advance_over_the_cap_needs_hr_and_the_general_manager(self):
        charge = self._charge(charge_type='advance', reason_type='advance',
                              reason="Emergency.", amount=5000.0)
        self.assertTrue(charge.above_cap)
        charge.with_user(self.accountant).action_confirm()
        self.assertEqual(charge.state, 'to_approve')

        charge.with_user(self.hr_officer).action_approve_hr()
        self.assertEqual(charge.state, 'to_approve', "HR alone is not enough above the cap")
        charge.with_user(self.gm).action_approve_gm()
        self.assertEqual(charge.state, 'approved')

        self.assertEqual(charge.approved_hr_by, self.hr_officer)
        self.assertEqual(charge.approved_gm_by, self.gm)
        self.assertFalse(charge.approved_finance_by, "Finance is no longer asked")

    def test_one_approver_cannot_stand_in_for_another(self):
        charge = self._charge(charge_type='advance', reason_type='advance',
                              reason="Emergency.", amount=5000.0)
        charge.with_user(self.accountant).action_confirm()
        with self.assertRaises(UserError):
            charge.with_user(self.hr_officer).action_approve_gm()
        with self.assertRaises(UserError):
            charge.with_user(self.finance).action_approve_hr()

    def test_an_over_cap_advance_cannot_be_forced_approved_without_its_approvals(self):
        """The state machine is not the only guard: writing the state directly is refused too."""
        charge = self._charge(charge_type='advance', reason_type='advance',
                              reason="Emergency.", amount=5000.0)
        with self.assertRaises(ValidationError):
            charge.write({'state': 'approved'})

    def test_the_cap_is_a_percentage_of_the_basic_wage_alone(self):
        """Stated explicitly by the user: 20% of the basic wage, and of nothing else.

        This used to also prove the fixed monthly transport allowance was excluded. That field no
        longer exists -- transport is earned by a journey now -- but the rule it was guarding is
        the same one: the cap follows `wage`, not any total that happens to be paid alongside it.
        """
        charge = self._charge(charge_type='advance', reason_type='advance',
                              reason="Advance.", amount=2500.0)
        self.assertEqual(self.employee.sudo().version_id.wage, 10000.0)
        self.assertEqual(charge.cap_amount, 2000.0)
        self.assertTrue(charge.above_cap)

    # ------------------------------------------------------------------ one advance at a time

    def test_no_new_advance_while_an_earlier_one_is_outstanding(self):
        first = self._charge(charge_type='advance', reason_type='advance',
                             reason="First.", amount=1000.0)
        self._approved(first)
        self.assertFalse(first.is_settled)

        with self.assertRaises(ValidationError) as caught:
            self._charge(charge_type='advance', reason_type='advance',
                         reason="Second.", amount=500.0)
        self.assertIn("1000", str(caught.exception))

    def test_a_settled_advance_does_not_block_the_next_one(self):
        first = self._charge(charge_type='advance', reason_type='advance',
                             reason="First.", amount=1000.0)
        self._approved(first)
        first.sudo().amount_repaid = 1000.0
        self.assertTrue(first.is_settled)

        second = self._charge(charge_type='advance', reason_type='advance',
                              reason="Second.", amount=500.0)
        self.assertTrue(second)

    def test_a_deduction_is_never_blocked_by_an_outstanding_advance(self):
        advance = self._charge(charge_type='advance', reason_type='advance',
                               reason="Advance.", amount=1000.0)
        self._approved(advance)
        deduction = self._charge(amount=300.0)
        self.assertTrue(deduction)

    # ------------------------------------------------------------------ into the payslip

    def test_approved_charges_reach_the_payslip_and_reduce_the_net(self):
        charge = self._approved(self._charge(amount=250.0))

        slip = self.env['hr.payslip'].create({
            'employee_id': self.employee.id,
            'date_from': date(2026, 8, 1),
            'date_to': date(2026, 8, 31),
            'contract_id': self.employee.sudo().version_id.id,
            'struct_id': self.structure.id,
        })
        self.assertEqual(slip.retail_charge_total, 250.0)
        slip.compute_sheet()

        def line(code):
            return sum(slip.line_ids.filtered(lambda l: l.code == code).mapped('total'))

        self.assertEqual(line('BASIC'), 10000.0)
        self.assertEqual(line('PEN'), -250.0, "deductions carry their own sign")
        self.assertFalse(slip.line_ids.filtered(lambda l: l.code == 'TRANSPORT'),
                         "nobody travelled, so there is no allowance line at all")
        self.assertEqual(line('GROSS'), 10000.0)
        self.assertAlmostEqual(line('NET'), 9750.0, places=2, msg="tax never reduces net")

    def test_a_charge_awaiting_approval_stays_out_of_the_payslip(self):
        """An advance still waiting on its third signature must not come out of anybody's pay
        while the answer is still open."""
        charge = self._charge(charge_type='advance', reason_type='advance',
                              reason="Emergency.", amount=5000.0)
        charge.with_user(self.accountant).action_confirm()
        self.assertEqual(charge.state, 'to_approve')

        slip = self.env['hr.payslip'].create({
            'employee_id': self.employee.id,
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'contract_id': self.employee.sudo().version_id.id,
            'struct_id': self.structure.id,
        })
        self.assertEqual(slip.retail_charge_total, 0.0)

    def test_confirming_the_payslip_marks_the_charges_carried(self):
        charge = self._approved(self._charge(amount=250.0))
        slip = self.env['hr.payslip'].create({
            'employee_id': self.employee.id,
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'contract_id': self.employee.sudo().version_id.id,
            'struct_id': self.structure.id,
        })
        slip.compute_sheet()
        slip.action_payslip_done()

        charge.invalidate_recordset()
        self.assertEqual(charge.state, 'posted')
        self.assertEqual(charge.payslip_id, slip)

    def test_a_posted_charge_is_frozen(self):
        charge = self._approved(self._charge(amount=250.0))
        charge.sudo().write({'state': 'posted'})
        with self.assertRaises(UserError):
            charge.write({'amount': 900.0})

    # ------------------------------------------------------------------ the payslip guard

    def test_an_empty_payslip_cannot_be_confirmed(self):
        """OCA's action_payslip_done has no validation at all: it computes and writes done. On
        this database every employee has an empty contract_date_start, which is exactly the
        condition that produces a blank confirmed payslip with a real reference number."""
        bare = self._employee()   # no wage, no contract date, no structure
        slip = self.env['hr.payslip'].create({
            'employee_id': bare.id,
            'date_from': date(2026, 8, 1), 'date_to': date(2026, 8, 31),
        })
        with self.assertRaises(UserError) as caught:
            slip.action_payslip_done()
        self.assertNotEqual(slip.state, 'done')
        self.assertIn("cannot be confirmed", str(caught.exception))

    def test_a_refusal_needs_a_reason(self):
        charge = self._charge(charge_type='advance', reason_type='advance',
                              reason="Emergency.", amount=5000.0)
        charge.with_user(self.accountant).action_confirm()
        with self.assertRaises(UserError):
            charge.with_user(self.hr_manager).action_refuse()
        charge.refusal_reason = "Already had one this quarter."
        charge.with_user(self.hr_manager).action_refuse()
        self.assertEqual(charge.state, 'refused')

    def test_a_zero_amount_is_refused(self):
        with self.assertRaises(ValidationError):
            self._charge(amount=0.0)

    # ------------------------------------------------------------------ scope

    def test_the_accountant_scope_is_their_own_branch_and_below(self):
        section = self.env['hr.department'].create(
            {'name': "Tills", 'parent_id': self.branch.id})
        self.accountant_employee.invalidate_recordset()
        scope = self.accountant_employee.retail_charge_scope_ids
        self.assertIn(self.branch, scope)
        self.assertIn(section, scope, "a section inside the branch is in scope")
        self.assertNotIn(self.other_branch, scope, "another branch is not")

    def test_an_employee_with_no_department_has_an_empty_scope(self):
        """`in` against an empty list matches nothing, definitively -- which is why the rule uses
        it rather than child_of, where a zero id raises and an empty list is not a guaranteed
        non-match."""
        loose = self._employee()
        loose.department_id = False
        loose.invalidate_recordset()
        self.assertFalse(loose.retail_charge_scope_ids)

    # ------------------------------------------------------------------ the daily rate

    def test_the_daily_rate_is_the_basic_wage_over_thirty(self):
        """Owner and the wage over 30, in every month whatever its length. It was
        over the schedule's working days in the month, which read as "26 days"."""
        version = self.employee.sudo().version_id
        self.assertAlmostEqual(version.retail_daily_rate, 10000 / 30, places=4)

    # ------------------------------------------------------------------ partial staffing The roles
    # are being filled one person at a time, so at any moment a level may hold nobody. The chain
    # must stop and SAY SO rather than skipping the level or failing obscurely.

    def test_an_unstaffed_level_blocks_clearly_instead_of_being_skipped(self):
        charge = self._charge(charge_type='advance', reason_type='advance',
                              reason="Emergency.", amount=5000.0)
        charge.with_user(self.accountant).action_confirm()
        self.assertEqual(charge.state, 'to_approve')

        # Take everybody out of the General Manager role: that level now holds nobody.
        self.env.ref('ar_hr.group_ceo').sudo().write({'user_ids': [(5, 0, 0)]})
        charge.invalidate_recordset()

        self.assertTrue(charge.approval_blocked)
        self.assertIn("General Manager", charge.approval_blocked_reason)

        # HR still works, and the request simply waits.
        charge.with_user(self.hr_officer).action_approve_hr()
        self.assertEqual(charge.state, 'to_approve',
                         "HR alone is not approval above the cap, however many roles are empty")

    def test_the_message_names_the_unfilled_role_rather_than_the_permission(self):
        """'You do not hold that role' and 'nobody holds it' are different problems, and only one
        of them is the reader's to fix."""
        charge = self._charge(charge_type='advance', reason_type='advance',
                              reason="Emergency.", amount=5000.0)
        charge.with_user(self.accountant).action_confirm()
        self.env.ref('ar_hr.group_ceo').sudo().write({'user_ids': [(5, 0, 0)]})

        with self.assertRaises(UserError) as caught:
            charge.with_user(self.hr_officer).action_approve_gm()
        message = str(caught.exception)
        self.assertIn("Nobody has been appointed", message)
        self.assertIn("General Manager", message)
        self.assertIn("has not been skipped", message)

    def test_a_filled_level_reports_as_not_blocked(self):
        charge = self._charge(charge_type='advance', reason_type='advance',
                              reason="Emergency.", amount=5000.0)
        charge.with_user(self.accountant).action_confirm()
        charge.invalidate_recordset()
        self.assertFalse(charge.approval_blocked,
                         "both roles are staffed in this test's fixtures")

    def test_the_base_administrator_does_not_count_as_appointing_somebody(self):
        """admin and __system__ belong to almost everything by construction. Counting them would
        report every role as filled while nobody real had been appointed -- the exact false
        reassurance this check exists to prevent."""
        Charge = self.env['retail.salary.charge']
        finance = self.env.ref('ar_hr.group_finance_manager')
        finance.sudo().write({'user_ids': [(5, 0, 0)]})
        admin = self.env.ref('base.user_admin')
        finance.sudo().write({'user_ids': [(4, admin.id)]})
        self.assertFalse(Charge._role_is_staffed('ar_hr.group_finance_manager'))

    # ------------------------------------------------------------------ overtime into the payslip

    def _overtime_attendance(self, state, proposer=None):
        """An attendance carrying two payable overtime hours in the payslip period."""
        att = self.env['hr.attendance'].sudo().create({
            'employee_id': self.employee.id,
            'check_in': date_time(2026, 8, 10, 6, 0, 0),
            'check_out': date_time(2026, 8, 10, 17, 0, 0),
            'retail_shift_day': date(2026, 8, 10),
            'retail_overtime_state': state,
            'retail_overtime_hours': 2.0,
            'retail_overtime_rate': 33.3333,
            'retail_overtime_amount': 66.67,
        })
        if proposer:
            att.retail_overtime_proposed_by = proposer
        return att

    def _payslip(self):
        return self.env['hr.payslip'].create({
            'employee_id': self.employee.id,
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'contract_id': self.employee.sudo().version_id.id,
            'struct_id': self.structure.id,
        })

    def test_hr_approved_overtime_reaches_the_payslip(self):
        self._overtime_attendance('approved')
        slip = self._payslip()
        self.assertEqual(slip.retail_overtime_hours, 2.0)
        self.assertAlmostEqual(slip.retail_overtime_amount, 66.67, places=2)

        slip.compute_sheet()
        line = sum(slip.line_ids.filtered(lambda l: l.code == 'OT').mapped('total'))
        self.assertAlmostEqual(line, 66.67, places=2)

        net = sum(slip.line_ids.filtered(lambda l: l.code == 'NET').mapped('total'))
        # 10000 basic + 66.67 overtime, no transport allowance set on this fixture; tax never
        # reduces net, so it does not appear here.
        self.assertAlmostEqual(net, 10066.67, places=2)

    def test_overtime_only_put_forward_does_not_reach_the_payslip(self):
        """The whole reason the approval was split in two. HR saying the hours were
        worked is not the General Manager saying they are paid, and paying on the first would
        make the second signature decorative."""
        self._overtime_attendance('proposed', proposer=self.hr_officer)

        slip = self._payslip()
        self.assertEqual(slip.retail_overtime_hours, 0.0)
        self.assertEqual(slip.retail_overtime_amount, 0.0)

        slip.compute_sheet()
        self.assertFalse(slip.line_ids.filtered(lambda l: l.code == 'OT'),
                         "no line at all, rather than a line reading zero")

    def test_refused_overtime_does_not_reach_the_payslip(self):
        self._overtime_attendance('refused')
        slip = self._payslip()
        self.assertEqual(slip.retail_overtime_amount, 0.0)

    def test_draft_overtime_does_not_reach_the_payslip(self):
        self._overtime_attendance('draft')
        slip = self._payslip()
        self.assertEqual(slip.retail_overtime_amount, 0.0)

    # ------------------------------------------------------------------ deduction days into pay

    def _deduction_day(self, days=0.5, day=date(2026, 8, 12)):
        """One attendance day carrying a lateness deduction, in the payslip's period."""
        return self.env['retail.attendance.day'].sudo().create({
            'employee_id': self.employee.id,
            'date': day,
            'state': 'deduction',
            'deduction_days': days,
        })

    def test_a_lateness_deduction_reaches_the_payslip_with_no_approval(self):
        """Half a day at the month's daily wage out of the pay, ungated.

        This is the one money figure on the payslip that nothing has to approve, and the asymmetry
        is deliberate. HR owns the attendance policy, so calculating against it applies an agreed
        rule rather than taking a decision -- and the approval that was briefly here produced a
        948-day queue nobody had time to clear.
        """
        self._deduction_day()
        slip = self._payslip()
        half_day = round(0.5 * 10000 / slip.retail_cycle_working_days, 2)

        self.assertEqual(slip.retail_lateness_days, 0.5)
        self.assertAlmostEqual(slip.retail_lateness_amount, half_day, places=2)

        slip.compute_sheet()
        line = sum(slip.line_ids.filtered(lambda l: l.code == 'LATE').mapped('total'))
        self.assertAlmostEqual(line, -half_day, places=2,
                               msg="a deduction is negative, and the rule owns the sign")

        net = sum(slip.line_ids.filtered(lambda l: l.code == 'NET').mapped('total'))
        self.assertAlmostEqual(net, 10000 - half_day, places=2, msg="tax never reduces net")

    def test_a_deduction_reaches_only_the_payslip_of_its_own_financial_month(self):
        """The 21st-to-20th cycle, not the calendar month: the 19th and the 22nd of the same
        calendar month sit in two different cycles, and neither payslip may see the other's day.
        """
        self._deduction_day(day=date(2026, 9, 19))   # inside Aug 21 - Sep 20
        self._deduction_day(days=0.25, day=date(2026, 9, 22))   # inside Sep 21 - Oct 20

        closing = self.env['hr.payslip'].create({
            'employee_id': self.employee.id,
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
            'contract_id': self.employee.sudo().version_id.id,
            'struct_id': self.structure.id,
        })
        opening = self.env['hr.payslip'].create({
            'employee_id': self.employee.id,
            'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20),
            'contract_id': self.employee.sudo().version_id.id,
            'struct_id': self.structure.id,
        })

        self.assertEqual(closing.retail_lateness_days, 0.5)
        self.assertEqual(opening.retail_lateness_days, 0.25)

    def test_an_advance_reaches_only_the_payslip_of_its_own_financial_month(self):
        """Two employees, not one: an employee may not carry two outstanding advances at once
        (_check_no_outstanding_advance), which is a different rule from the one under test here --
        that a payslip only ever sees an advance recorded inside its own cycle."""
        closing_employee = self.employee
        opening_employee = self._employee(department_id=self.branch.id, wage=10000.0)

        old_advance = self._charge(employee_id=closing_employee.id,
                                   charge_type='advance', reason_type='advance',
                                   reason="Advance recorded in the closing cycle.",
                                   amount=500.0, date=date(2026, 9, 19))
        self._approved(old_advance)
        new_advance = self._charge(employee_id=opening_employee.id,
                                   charge_type='advance', reason_type='advance',
                                   reason="Advance recorded in the opening cycle.",
                                   amount=300.0, date=date(2026, 9, 22))
        self._approved(new_advance)

        closing = self.env['hr.payslip'].create({
            'employee_id': closing_employee.id,
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
            'contract_id': closing_employee.sudo().version_id.id,
            'struct_id': self.structure.id,
        })
        opening = self.env['hr.payslip'].create({
            'employee_id': opening_employee.id,
            'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20),
            'contract_id': opening_employee.sudo().version_id.id,
            'struct_id': self.structure.id,
        })

        self.assertEqual(closing.retail_advance_ids, old_advance)
        self.assertEqual(opening.retail_advance_ids, new_advance)

    def test_overtime_is_gated_and_lateness_is_not(self):
        """The two halves of the same design, asserted together so neither drifts alone.

        Overtime only put forward contributes nothing, because whether a branch needed those hours
        is a fresh judgement. Lateness contributes immediately, because it is the application of a
        policy that was agreed in advance.
        """
        self._overtime_attendance('proposed', proposer=self.hr_officer)
        self._deduction_day()

        slip = self._payslip()
        self.assertEqual(slip.retail_overtime_amount, 0.0,
                         "hours merely put forward are not paid")
        self.assertAlmostEqual(
            slip.retail_lateness_amount,
            round(0.5 * 10000 / slip.retail_cycle_working_days, 2), places=2,
            msg="lateness needs no second signature")

        slip.compute_sheet()
        self.assertFalse(slip.line_ids.filtered(lambda l: l.code == 'OT'))
        self.assertTrue(slip.line_ids.filtered(lambda l: l.code == 'LATE'))

    def test_the_payslip_says_whether_the_month_was_closed(self):
        """Surfaced rather than enforced. A payslip run before the close is legitimate; the flag
        is there so nobody mistakes a figure that can still move for a final one."""
        day = self._deduction_day()
        slip = self._payslip()
        self.assertFalse(slip.retail_deduction_month_closed)

        # Scoped to this test's own branch. An unscoped close covers the whole company and
        # collides with any real close HR has made for the same month -- which is exactly what
        # happened once HR started closing August. A test builds its own data and never reads,
        # or blocks on, the company's.
        close = self.env['retail.attendance.month.close'].create({
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'department_id': self.branch.id,
        })
        close.with_user(self.gm).action_close()

        before = slip.retail_lateness_amount
        slip.invalidate_recordset()
        self.assertTrue(slip.retail_deduction_month_closed)
        self.assertAlmostEqual(slip.retail_lateness_amount, before, places=2,
                               msg="closing fixes the figure, it does not change it")

    def test_the_lateness_rule_is_actually_attached_to_the_structure(self):
        """Asserting on the payslip LINE, not on the rule existing.

        The structure is seeded inside noupdate, so a rule added to rule_ids in the XML is created
        and linked to nothing on an existing database: live, correct, and contributing zero. That
        has now happened twice in this module, and both times the only thing that caught it was a
        test that looked at the output rather than at the rulebook.
        """
        rule = self.env.ref('ar_payroll.rule_lateness')
        self.assertIn(rule, self.structure.rule_ids)

        self._deduction_day()
        slip = self._payslip()
        slip.compute_sheet()
        self.assertTrue(slip.line_ids.filtered(lambda l: l.code == 'LATE'))

    # ------------------------------------------------------------------ transport is a journey

    def _travel(self, state='approved', amount=100.0,
                date_from=date(2026, 8, 10), date_to=date(2026, 8, 12)):
        """An approved transfer between branches, which is what now earns an allowance.

        Both figures are supplied at the approved floor. The policy is a minimum rather than a
        target, so anything below it is refused and anything above it needs a written reason --
        the floor is the one value that needs neither.
        """
        request = self.env['retail.travel.allowance.request'].sudo().create({
            'employee_id': self.employee.id,
            'travel_type': 'branch',
            'date_from': date_from,
            'date_to': date_to,
            'purpose': "Covering the other branch for two days.",
            'from_department_id': self.branch.id,
            'to_department_id': self.other_branch.id,
            'transfer_allowance': amount,
            'branch_meal_allowance': amount,
        })
        request.write({'state': state})
        return request

    def test_no_journey_and_no_fixed_allowance_means_no_line_at_all(self):
        """Neither source present -- this fixture's contract has no transport allowance set."""
        slip = self._payslip()
        self.assertEqual(slip.retail_travel_total, 0.0)
        self.assertFalse(self.employee.sudo().version_id.retail_transport_allowance)

        slip.compute_sheet()
        self.assertFalse(slip.line_ids.filtered(lambda l: l.code == 'TRANSPORT'),
                         "no line, rather than a line reading zero")

    def test_an_approved_journey_is_what_puts_the_allowance_on_the_payslip(self):
        request = self._travel(amount=300.0)
        slip = self._payslip()

        self.assertIn(request, slip.retail_travel_ids)
        self.assertEqual(slip.retail_travel_total, request.total_amount)

        slip.compute_sheet()
        line = sum(slip.line_ids.filtered(lambda l: l.code == 'TRANSPORT').mapped('total'))
        self.assertAlmostEqual(line, request.total_amount, places=2)

    def test_a_request_that_is_not_approved_pays_nothing(self):
        """Draft, submitted and refused are all answers that have not been given yet, or have
        been given the other way."""
        for state in ('draft', 'submitted', 'refused'):
            request = self._travel(state=state)
            slip = self._payslip()
            self.assertEqual(slip.retail_travel_total, 0.0,
                             "a %s request must not reach pay" % state)
            slip.action_payslip_cancel()  # one open payslip a month
            request.sudo().unlink()

    def test_an_allowance_already_paid_by_hand_is_not_paid_again(self):
        """Two disbursement routes exist -- HR pressing Mark Paid, and a payslip carrying it.
        Whichever runs first, the other must find nothing to pay."""
        request = self._travel()
        request.with_user(self.hr_manager).action_mark_paid()
        self.assertEqual(request.state, 'paid')

        slip = self._payslip()
        self.assertEqual(slip.retail_travel_total, 0.0)

    def test_confirming_the_payslip_marks_the_journey_paid(self):
        request = self._travel()
        slip = self._payslip()
        slip.compute_sheet()
        # Confirmed as the test user, like the charges test above: OCA's action_payslip_done
        # recomputes and therefore deletes payslip lines, which needs Payroll/Officer rather than
        # anything of ours. The guard being exercised here is the travel one, not that ACL.
        slip.action_payslip_done()

        request.invalidate_recordset()
        self.assertEqual(request.state, 'paid')
        self.assertEqual(request.payslip_id, slip)
        # And HR can no longer disburse it a second time by hand.
        with self.assertRaises(UserError):
            request.with_user(self.hr_manager).action_mark_paid()

    def test_a_journey_that_ended_in_another_month_waits_for_that_payslip(self):
        self._travel(date_from=date(2026, 9, 28), date_to=date(2026, 10, 2))
        slip = self._payslip()
        self.assertEqual(slip.retail_travel_total, 0.0,
                         "matched on the date the journey ended, so it is paid once and in the "
                         "month it finished")

    def test_the_fixed_allowance_and_an_approved_journey_both_add_to_one_line(self):
        """Restored the two are additive, not a choice between them.

        Confirmed with the user that a standing monthly allowance and an approved journey in the
        same period are both paid, on the same TRANSPORT line -- not one or the other."""
        self.employee.sudo().version_id.retail_transport_allowance = 400.0
        request = self._travel(amount=300.0)
        slip = self._payslip()

        slip.compute_sheet()
        line = sum(slip.line_ids.filtered(lambda l: l.code == 'TRANSPORT').mapped('total'))
        self.assertAlmostEqual(line, 400.0 + request.total_amount, places=2,
                               msg="the fixed allowance and the approved journey both count")

    def test_the_fixed_allowance_alone_still_produces_a_line(self):
        """No journey at all must not silently drop the standing allowance."""
        self.employee.sudo().version_id.retail_transport_allowance = 250.0
        slip = self._payslip()

        slip.compute_sheet()
        line = sum(slip.line_ids.filtered(lambda l: l.code == 'TRANSPORT').mapped('total'))
        self.assertAlmostEqual(line, 250.0, places=2)

    # ------------------------------------------------------------------ finance: total, then detail

    def test_closing_a_month_raises_the_request_with_its_headline_rows(self):
        """Closing raises the request, and the request opens on the figure plus branch rows."""
        self._deduction_day()
        slip = self._payslip()
        slip.action_payslip_done()
        net = sum(slip.line_ids.filtered(lambda l: l.code == 'NET').mapped('total'))

        close = self.env['retail.attendance.month.close'].create({
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'department_id': self.branch.id,
        })
        close.with_user(self.gm).action_close()

        request = close.expense_approval_id
        self.assertTrue(request)
        self.assertEqual(request.expense_type, 'payroll')
        self.assertEqual(request.state, 'to_approve')
        self.assertAlmostEqual(request.total_amount, net, places=2)
        self.assertIn('Payroll', request.description)
        self.assertTrue(request.line_ids, "the request opens on a split, not a bare number")
        self.assertIn(self.branch.name, request.line_ids.mapped('name'))
        self.assertTrue(request.detail_available, "Full Detail has somewhere to go")

    def test_full_detail_opens_the_payroll_report_and_decides_nothing(self):
        """The entry point is the separation, not the content. Finance arrives through the expense
        request and can walk into the whole breakdown; what it cannot do from the report is
        approve, because the two buttons stay on the request and one question has one place."""
        self._deduction_day()
        self._payslip().action_payslip_done()
        close = self.env['retail.attendance.month.close'].create({
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'department_id': self.branch.id,
        })
        close.with_user(self.gm).action_close()

        action = close.expense_approval_id.action_view_detail()

        self.assertEqual(action['res_model'], 'retail.payroll.summary')
        summary = self.env['retail.payroll.summary'].browse(action['res_id'])
        self.assertTrue(summary.line_ids)
        for absent in ('state', 'action_approve', 'action_refuse'):
            self.assertFalse(
                absent in summary._fields or hasattr(summary, absent),
                "%s on the report would be a second place to approve" % absent)

    def test_the_detail_splits_the_branch_the_way_the_payslip_does(self):
        """The columns are the payslip rule codes themselves. A parallel definition of "overtime
        for the month" disagrees with the payslip the first time either changes alone, and the
        payslip is the one that gets paid."""
        self._deduction_day()
        slip = self._payslip()
        slip.action_payslip_done()
        close = self.env['retail.attendance.month.close'].create({
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'department_id': self.branch.id,
        })
        close.with_user(self.gm).action_close()
        summary = close.payroll_summary_id

        line = summary.line_ids.filtered(lambda l: l.department_id == self.branch)
        self.assertTrue(line)
        for code, field in (('BASIC', 'basic_amount'), ('NET', 'total_amount')):
            expected = sum(slip.line_ids.filtered(lambda l: l.code == code).mapped('total'))
            self.assertAlmostEqual(line[field], expected, places=2,
                                   msg="%s must match the payslip" % code)
        deductions = sum(slip.line_ids.filtered(
            lambda l: l.category_id.code == 'DED').mapped('total'))
        self.assertAlmostEqual(line.charge_amount, deductions, places=2,
                               msg="every deduction line of the payslip, with its sign")

    def test_a_request_raised_before_the_payslips_can_be_recalculated(self):
        """A month is closed before its payslips are computed, so the request is born reading zero
        and would stay there. Recalculating is what makes a late correction visible."""
        # Closing the month judges its days, and with no roster they come back with no shift and
        # no fingerprint, which holds the payslip (test_unjudged_days). Not fingerprinted, the
        # person is paid, and what is tested is the request following the payslip.
        self.employee.sudo().retail_fingerprint_mode = 'none'
        close = self.env['retail.attendance.month.close'].create({
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'department_id': self.branch.id,
        })
        close.with_user(self.gm).action_close()
        request = close.expense_approval_id
        self.assertEqual(request.total_amount, 0.0)

        slip = self._payslip()
        slip.action_payslip_done()
        net = sum(slip.line_ids.filtered(lambda l: l.code == 'NET').mapped('total'))
        request._retail_refresh_figures()

        self.assertAlmostEqual(request.total_amount, net, places=2)

    def test_finance_reads_payroll_and_changes_nothing(self):
        """Confirmed with the user: the Finance Manager may open the full detail, but approving
        spending and editing a payslip are different acts and only the first is this role."""
        finance = self._user_in('ar_hr.group_finance_manager', 'charge.finance.detail')

        self.assertTrue(finance.has_group(
            'ar_expense_approval.group_expense_approver'),
            "the finance manager is the expense approver")

        for model in ('hr.payslip', 'hr.payslip.line', 'retail.payroll.summary'):
            self.assertTrue(
                self.env[model].with_user(finance).has_access('read'),
                "finance must be able to read %s to open the detail" % model)
            for forbidden in ('write', 'create', 'unlink'):
                self.assertFalse(
                    self.env[model].with_user(finance).has_access(forbidden),
                    "finance must not %s %s" % (forbidden, model))

    # ------------------------------------------------------------------ after HR has approved

    def test_the_branch_cannot_change_an_approved_deduction(self):
        charge = self._approved(self._charge())

        with self.assertRaises(UserError):
            charge.with_user(self.accountant).write({'amount': 10.0})
        with self.assertRaises(UserError):
            charge.with_user(self.accountant).write({'reason_type': 'penalty'})
        with self.assertRaises(UserError):
            charge.with_user(self.accountant).action_reset_to_draft()
        self.assertEqual(charge.amount, 250.0)
        self.assertEqual(charge.state, 'approved')
