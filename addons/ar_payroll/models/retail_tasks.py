from odoo import _, api, fields, models


class RetailTaskBoardPayroll(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        user = self.env.user
        if user.has_group('hr.group_hr_user'):
            tasks.append(self._task(
                'payroll_not_ready', _("Employees not ready for payroll"), 'hr.employee',
                [('retail_payroll_ready', '=', False)], 'fa-user-times', sequence=40,
                action='ar_payroll.action_retail_payroll_not_ready'))
        Charge = self.env['retail.salary.charge']
        # The approver, not the group, like every other approval on the board: the owner holds the
        # group to read and is asked nothing. What HR's own work used to wait for -- the General
        # Manager, and the operations manager for a settlement undone -- HR decides, and with it
        # whatever is still waiting.
        if user._retail_decides_hr_work():
            for key, label, model, action in (
                    ('gm_wage_changes', _("Wage changes to confirm"), 'retail.wage.change',
                     'ar_payroll.action_retail_wage_change'),
                    ('gm_settlements', _("End-of-service settlements to approve"),
                     'retail.final.settlement', 'ar_payroll.action_retail_final_settlement'),
                    ('gm_violations', _("Violations waiting for approval"), 'retail.violation',
                     'ar_payroll.action_violation')):
                tasks.append(self._task(key, label, model, [('gm_state', '=', 'pending')],
                                        'fa-gavel', sequence=3, action=action))
            tasks.append(self._task(
                'payslips_to_approve', _("Payslips to approve"), 'hr.payslip',
                [('retail_gm_state', '=', 'pending')], 'fa-money', sequence=2,
                action='ar_payroll.action_payslip_gm_pending'))
            tasks.append(self._task(
                'ops_settlement_undo', _("Settlement cancellations to approve"),
                'retail.settlement.undo', [('gm_state', '=', 'pending')], 'fa-undo',
                sequence=3, action='ar_payroll.action_retail_settlement_undo'))
        if user._retail_decides_hr_work():
            # Waivers that waited for the General Manager are HR's to decide
            # (migrations/19.0.1.45.0), as every waiver HR makes now applies at once. Not the
            # officer's own: another decides those.
            waiting = [('state', '=', 'pending'), ('employee_id.user_id', '!=', user.id)]
            tasks.append(self._task(
                'waivers_to_confirm', _("Deductions waived by HR, to confirm"),
                'retail.deduction.waiver', waiting, 'fa-gavel', sequence=7,
                action='ar_payroll.action_deduction_waiver_pending',
                context={'search_default_pending': 1}))
        if user._retail_is_gm_approver():
            tasks.append(self._task(
                'gm_holiday_cash', _("Official holiday balance to pay"),
                'retail.holiday.cash.request', [('state', '=', 'to_approve')], 'fa-calendar',
                sequence=7, action='ar_payroll.action_holiday_cash_request',
                context={'search_default_to_approve': 1}))
        if user.has_group(Charge.HR_APPROVER):
            # Not the ones this officer recorded, nor his own: those need another officer's
            # signature.
            tasks.append(self._task(
                'charges_hr', _("Deductions and advances to approve"), 'retail.salary.charge',
                [('state', '=', 'to_approve'), ('approved_hr_by', '=', False),
                 ('recorded_by', '!=', user.id), ('employee_id.user_id', '!=', user.id)],
                'fa-money', sequence=30, action='ar_payroll.action_salary_charge_to_approve'))
        if user._retail_is_gm_approver():
            tasks.append(self._task(
                'charges_gm', _("Advances above the limit, and HR's own, to approve"),
                'retail.salary.charge',
                [('state', '=', 'to_approve'), ('gm_required', '=', True),
                 ('approved_gm_by', '=', False)],
                'fa-money', sequence=31, action='ar_payroll.action_salary_charge_to_approve'))
        if user.has_group(Charge.OPS_APPROVER) and not user._retail_is_watch_only():
            tasks.append(self._task(
                'charges_operations', _("Branch penalties over a day to approve"),
                'retail.salary.charge',
                [('state', '=', 'to_approve'), ('operations_required', '=', True),
                 ('approved_operations_by', '=', False)],
                'fa-money', sequence=31, action='ar_payroll.action_salary_charge_to_approve'))
        if user.has_group('hr.group_hr_user'):
            tasks.append(self._task(
                'directives_open', _("Directives to the branches, still open"),
                'retail.directive', [('state', '=', 'open')], 'fa-bullhorn', sequence=16,
                action='ar_payroll.action_retail_directive',
                context={'search_default_open': 1}))
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        decide = self._guide_decide()
        charge_open = _("Open each one: the employee, the amount and the reason.")
        charge_done = _("It leaves this list once you sign or refuse it.")
        guides.update({
            'payroll_not_ready': self._guide(
                _("Employees whose payslip would come out wrong without a word: no salary, no "
                  "contract start, no job or no national ID."),
                [_("Open the list: the column “Missing for payroll” says what each one lacks."),
                 _("Open the employee and fill it in.")],
                _("Each one leaves this list once nothing is missing.")),
            'gm_wage_changes': self._guide(
                _("Changes to somebody's pay waiting for approval: they apply only once you "
                  "confirm."),
                [_("Open each one: the old wage, the new one and from when."),
                 _("Press “Approve”, or “Refuse” and the wage stays as it was.")]),
            'gm_settlements': self._guide(
                _("End-of-service settlements sent for approval: nothing is paid until you "
                  "approve."),
                [_("Open each one and read the figures: what is due and what is deducted."),
                 decide]),
            'gm_violations': self._guide(
                _("Violations sent for approval: their penalty waits for you before it is "
                  "booked."),
                [_("Open each one: the employee, what happened and the penalty."), decide]),
            'payslips_to_approve': self._guide(
                _("Payslips sent for approval, waiting for you before they are paid."),
                [_("Open the list: one line per person, with the net pay."),
                 _("Open any you want in full: “Details” shows every line of it."),
                 _("Press “Approve”, or “Refuse” with the reason.")]),
            'waivers_to_confirm': self._guide(
                _("Attendance deductions HR waived, waiting for your confirmation."),
                [_("Open each one: the day, the days waived and HR's reason."),
                 _("Press “Confirm”, or “Refuse” and the deduction comes back.")]),
            'gm_holiday_cash': self._guide(
                _("Employees asking to be paid their official holiday balance in cash, sent on "
                  "by HR."),
                [_("Open each request: the days and what they come to."),
                 _("Press “Approve” and it is paid with the next payslip, or “Refuse”.")]),
            'ops_settlement_undo': self._guide(
                _("Requests to cancel an end-of-service settlement already settled, with the "
                  "reason."),
                [_("Open each one: who, which settlement and why."),
                 _("Press “Approve”, and the advance it recovered is owed again; or “Refuse”.")]),
            'charges_hr': self._guide(
                _("Deductions and advances another HR officer recorded: they need a second "
                  "signature."),
                [charge_open, _("Press “Approve (HR)”, or “Refuse”.")], charge_done),
            'charges_gm': self._guide(
                _("Advances above the limit, and advances for a member of HR: they need your "
                  "signature."),
                [charge_open, _("Press “Approve (General Manager)”, or “Refuse”.")],
                charge_done),
            'charges_operations': self._guide(
                _("Penalties of more than a day on branch staff: they need your signature."),
                [charge_open, _("Press “Approve (Operations Manager)”, or “Refuse”.")],
                charge_done),
            'directives_open': self._guide(
                _("Work the management sent a branch, with a deadline. Not done in time, it "
                  "becomes a violation on whoever runs the branch then."),
                [_("Open each one and tell the branch what is asked and by when."),
                 _("Once the branch says it is done, press “Done”.")],
                _("It leaves this list once it is marked done, or the sender withdraws it.")),
        })
        return guides


class RetailAttendanceMonthClosePayroll(models.Model):
    _inherit = 'retail.attendance.month.close'

    charge_to_approve_count = fields.Integer(
        compute='_compute_pending_checks', string="Deductions and advances not yet approved")
    employee_not_ready_count = fields.Integer(
        compute='_compute_pending_checks', string="Employees not ready for payroll")

    def _retail_charge_to_approve_domain(self):
        self.ensure_one()
        return [('state', '=', 'to_approve'),
                ('date', '>=', self.date_from), ('date', '<=', self.date_to)] \
            + self._retail_close_scope()

    def _retail_not_ready_domain(self):
        self.ensure_one()
        return [('retail_payroll_ready', '=', False)] + self._retail_close_scope()

    def _retail_step_fields(self):
        return super()._retail_step_fields() + ['charge_to_approve_count',
                                                    'employee_not_ready_count']

    def _retail_close_steps(self):
        steps = super()._retail_close_steps()
        charges = self.env['retail.salary.charge'].sudo().search_count(
            self._retail_charge_to_approve_domain())
        # Who this month's payslips would get wrong without a word.
        not_ready = self.env['hr.employee'].sudo().search_count(
            self._retail_not_ready_domain())
        return steps + [
            ('charge_to_approve_count', _("Deductions and advances not yet approved"), charges),
            ('employee_not_ready_count', _("Employees not ready for payroll"), not_ready)]

    def action_view_charges_to_approve(self):
        return self._retail_step_action(
            _("Deductions and advances not yet approved"), 'retail.salary.charge',
            self._retail_charge_to_approve_domain(), 'ar_payroll.view_salary_charge_list')

    def action_view_employees_not_ready(self):
        # The readiness flag and the gaps name the wage, so they are HR's to list.
        if not self.env.user.has_group('hr.group_hr_user'):
            return self._retail_not_your_list()
        return self._retail_step_action(
            _("Employees not ready for payroll"), 'hr.employee',
            self._retail_not_ready_domain(),
            'ar_payroll.view_employee_list_retail_payroll_readiness')


class RetailResignationAdvances(models.Model):
    """An advance not yet recovered is deducted in the final settlement: the checklist says how
    much, so nobody signs the clearance without knowing."""
    _inherit = 'retail.resignation'

    def _retail_exit_checks(self):
        checks = super()._retail_exit_checks()
        left = sum(self.env['retail.salary.charge'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('charge_type', '=', 'advance'),
            ('state', 'in', ('approved', 'posted'))]).mapped('residual'))
        detail = _("%(amount)s left, deducted in the final settlement",
                   amount="{:,.2f}".format(left)) if left else ""
        return checks + [(_("Advances recovered"), not left, detail)]
