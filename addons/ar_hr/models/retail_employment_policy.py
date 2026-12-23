"""The employment clauses of the work regulation.

  clause 3 hiring documents complete within 30 days of hiring -- an ALERT only: HR and the branch are told; pay is not touched
  clause 9 probation is three months from the hire date
  clause 25 a resignation gives 15 to 30 days' notice, states its reason, and is settled on the
             10th of the month
  clause 27 on leaving, everything in the employee's custody is handed back and cleared with the
             HR manager
"""
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import plaintext2html

DOCUMENTS_DAYS = 30
PROBATION_MONTHS = 3
NOTICE_MIN_DAYS = 15
CONTRACT_NOTICE_DAYS = 30
CONTRACT_LAST_NOTICE_DAYS = 7
# The regulation took effect on this day. People hired before it were hired under no 30-day rule,
# and alerting on every one of them flagged the whole staff as overdue on the first run.
REGULATION_DATE = date(2026, 9, 28)


def _hr_officers(env):
    """Who stands for "the HR manager" in the regulation: every HR officer, since the five have
    the same rights. hr.group_hr_manager holds nobody but the administrator here."""
    return env['retail.task.board']._retail_hr_officers()


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    retail_documents_complete = fields.Boolean(
        string="Hiring documents complete", groups='hr.group_hr_user', tracking=True,
        help="Clause 3 of the work regulation: the hiring documents are due within 30 days of the "
             "hire date. Tick once every document is on file.")
    retail_documents_due = fields.Date(
        string="Hiring documents due", compute='_compute_retail_policy_dates', store=True,
        groups='hr.group_hr_user')
    retail_probation_end = fields.Date(
        string="Probation ends", compute='_compute_retail_policy_dates', store=True,
        groups='hr.group_hr_user',
        help="Clause 9 of the work regulation: three months from the hire date.")
    # The date each alert was raised for. An open to-do was the only record of having told
    # anybody, and Odoo archives a to-do once it is marked done, so the next morning's run raised
    # it again, every day. Kept as the date rather than a tick so a corrected hire date alerts
    # afresh.
    retail_documents_alerted = fields.Date(groups='hr.group_hr_user', copy=False)
    retail_probation_alerted = fields.Date(groups='hr.group_hr_user', copy=False)
    # The contract end each reminder was raised for, a month and a week ahead.
    retail_contract_end_alerted = fields.Date(groups='hr.group_hr_user', copy=False)
    retail_contract_end_alerted_week = fields.Date(groups='hr.group_hr_user', copy=False)

    @api.depends('hire_date')
    def _compute_retail_policy_dates(self):
        for employee in self:
            hired = employee.hire_date
            employee.retail_documents_due = hired + timedelta(days=DOCUMENTS_DAYS) \
                if hired else False
            employee.retail_probation_end = hired + relativedelta(months=PROBATION_MONTHS) \
                if hired else False

    @api.model
    def _cron_retail_employment_alerts(self):
        """Every day: hiring documents overdue (clause 3), probation ending within a week
        (clause 9), and a contract ending within a month. One task per person per subject, not
        one a day."""
        today = fields.Date.context_today(self)
        Employee = self.sudo()
        hr_officers = _hr_officers(self.env)

        def in_their_language(user):
            # The job runs with no language, so the to-dos came out in English on the Arabic
            # screens: each is written in its reader's.
            return self.with_context(lang=user.lang or 'ar_001').env

        def remind(employee, words):
            """words(env, dated) -> (summary, note), in that env's language. The dates are HR's
            fields: the branch is told the same alert without them."""
            users = hr_officers | employee._retail_request_decider().user_id
            for user in users:
                summary, note = words(in_their_language(user), user.has_group('hr.group_hr_user'))
                english = words(self.with_context(lang='en_US').env, False)[0]
                if not employee.activity_ids.filtered(
                        lambda a: a.summary in (summary, english) and a.user_id == user):
                    employee.activity_schedule(
                        'mail.mail_activity_data_todo', user_id=user.id, summary=summary,
                        note=note)

        for employee in Employee.search([
                ('retail_is_executive', '=', False),
                ('retail_documents_complete', '=', False),
                ('hire_date', '>=', REGULATION_DATE),
                ('retail_documents_due', '<', today)]):
            if employee.retail_documents_alerted == employee.retail_documents_due:
                continue
            remind(employee, lambda env, dated, employee=employee: (
                env._("Hiring documents overdue (clause 3)"),
                env._("%(employee)s was hired on %(hired)s and the hiring documents were due by "
                      "%(due)s.", employee=employee.name, hired=employee.hire_date,
                      due=employee.retail_documents_due) if dated else
                env._("%(employee)s's hiring documents are overdue.", employee=employee.name)))
            employee.retail_documents_alerted = employee.retail_documents_due

        for employee in Employee.search([
                ('retail_is_executive', '=', False),
                ('retail_probation_end', '>=', today),
                ('retail_probation_end', '<=', today + timedelta(days=7))]):
            if employee.retail_probation_alerted == employee.retail_probation_end:
                continue
            remind(employee, lambda env, dated, employee=employee: (
                env._("Probation ends (clause 9)"),
                env._("%(employee)s's three-month probation ends on %(end)s.",
                      employee=employee.name, end=employee.retail_probation_end) if dated else
                env._("%(employee)s's three-month probation ends within a week.",
                      employee=employee.name)))
            employee.retail_probation_alerted = employee.retail_probation_end

        # A contract running out: a month ahead to decide on the renewal, and again a week ahead if
        # it is still open. HR's alone -- a contract's dates are not the branch's to see. Somebody
        # leaving already has the end the resignation wrote, and nothing to renew.
        for employee in Employee.search([
                ('retail_is_executive', '=', False),
                ('contract_date_end', '>=', today),
                ('contract_date_end', '<=', today + timedelta(days=CONTRACT_NOTICE_DAYS)),
                ('departure_date', '=', False)]):
            end = employee.contract_date_end
            week = end <= today + timedelta(days=CONTRACT_LAST_NOTICE_DAYS)
            if employee.retail_contract_end_alerted_week == end or (
                    not week and employee.retail_contract_end_alerted == end):
                continue
            for user in hr_officers:
                env = in_their_language(user)
                summary = env._("Contract ends on %(end)s", end=end)
                note = env._("%(employee)s's contract ends on %(end)s. Renew it -- a new end date "
                             "on the contract -- or record the departure.",
                             employee=employee.name, end=end)
                employee.activity_schedule(
                    'mail.mail_activity_data_todo', user_id=user.id, summary=summary, note=note,
                    date_deadline=end)
            employee.retail_contract_end_alerted = end
            if week:
                employee.retail_contract_end_alerted_week = end
        return True


class RetailResignation(models.Model):
    _name = 'retail.resignation'
    _description = 'Resignation'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'retail.guarded.state']
    _order = 'submitted_on desc, id desc'

    # Moved only by the buttons below, each checking who presses it.
    _retail_guarded_fields = ('state', 'accepted_by', 'cleared_by')
    name = fields.Char(compute='_compute_name', store=True)
    employee_id = fields.Many2one('hr.employee', required=True, index=True, tracking=True,
                                  ondelete='restrict')
    department_id = fields.Many2one(related='employee_id.department_id', store=True)
    submitted_on = fields.Date(string="Notice given on", required=True,
                               default=fields.Date.context_today, tracking=True)
    last_working_day = fields.Date(
        required=True, tracking=True,
        help="Clause 25: at least 15 days after the notice is given, up to 30.")
    reason = fields.Text(required=True, tracking=True,
                         help="Clause 25: a resignation states its reason.")
    settlement_date = fields.Date(
        compute='_compute_settlement_date', store=True,
        help="Clause 25: the final settlement is paid on the 10th -- the 10th after the "
             "financial month of the last working day.")
    custody_ids = fields.One2many('retail.resignation.custody', 'resignation_id',
                                  string="Custody to hand back")
    custody_cleared = fields.Boolean(compute='_compute_custody_cleared', store=True)
    state = fields.Selection(
        [('draft', 'Draft'), ('submitted', 'Submitted'), ('accepted', 'Accepted'),
         ('cleared', 'Cleared'), ('cancelled', 'Withdrawn')],
        default='draft', required=True, tracking=True, index=True)
    accepted_by = fields.Many2one('res.users', readonly=True, tracking=True)
    cleared_by = fields.Many2one('res.users', readonly=True, tracking=True)

    @api.depends('employee_id', 'last_working_day')
    def _compute_name(self):
        for record in self:
            record.name = "%s - %s" % (record.employee_id.name or '', record.last_working_day or '')

    @api.depends('last_working_day')
    def _compute_settlement_date(self):
        for record in self:
            day = record.last_working_day
            if not day:
                record.settlement_date = False
                continue
            record.settlement_date = self.env['res.company']._retail_final_pay_day(day)

    @api.depends('custody_ids.returned')
    def _compute_custody_cleared(self):
        for record in self:
            record.custody_cleared = all(record.custody_ids.mapped('returned'))

    @api.constrains('submitted_on', 'last_working_day')
    def _check_notice(self):
        for record in self:
            if record.last_working_day and record.submitted_on and \
                    record.last_working_day < record.submitted_on + timedelta(days=NOTICE_MIN_DAYS):
                raise ValidationError(_(
                    "Clause 25: a resignation gives at least %(days)s days' notice. Notice given "
                    "on %(given)s means the last working day is %(earliest)s at the earliest.",
                    days=NOTICE_MIN_DAYS, given=record.submitted_on,
                    earliest=record.submitted_on + timedelta(days=NOTICE_MIN_DAYS)))

    def _is_hr(self):
        return self.env.su or self.env.user.has_group('hr.group_hr_user')

    def write(self, vals):
        if 'employee_id' in vals and not self.env.su and any(
                r.state != 'draft' and r.employee_id.id != vals['employee_id'] for r in self):
            raise UserError(_("A submitted resignation stays with the person who gave it."))
        previous = {r.id: r.last_working_day for r in self}
        result = super().write(vals)
        if 'last_working_day' in vals:
            # The departure date written on acceptance follows the last day when HR moves it.
            self.filtered(lambda r: r.state == 'accepted')._retail_set_last_day(previous)
        return result

    def action_submit(self):
        self.check_access('write')
        officers = _hr_officers(self.env)
        for record in self.filtered(lambda r: r.state == 'draft'):
            record.sudo().state = 'submitted'
            for officer in officers:
                record.activity_schedule('mail.mail_activity_data_todo', user_id=officer.id,
                                         summary=_("Resignation to review"), note=record.reason)
        return True

    def _check_hr(self):
        if not self._is_hr():
            raise UserError(_("A resignation is accepted and cleared by HR."))

    def action_accept(self):
        self._check_hr()
        accepted = self.filtered(lambda r: r.state == 'submitted')
        accepted.sudo().write({'state': 'accepted', 'accepted_by': self.env.uid})
        accepted._retail_set_last_day()
        return True

    def _retail_set_last_day(self, previous=None):
        """The person is leaving on the last working day: say so on their file now, without
        archiving them. Until the clearance wrote it nothing knew they were going, and every
        rostered or fixed-shift day between the last day and the clearance -- which waits on the
        custody, sometimes for weeks -- was judged an absence of a day and a half.

        A contract that already ends sooner keeps its end; `previous` (record id -> the last day
        before HR moved it) tells an end this wrote itself, which follows the new last day."""
        previous = previous or {}
        for record in self:
            employee = record.employee_id.sudo()
            last = record.last_working_day
            employee.departure_date = last
            version = employee.version_id
            end = version.contract_date_end
            if version.contract_date_start and version.contract_date_start <= last and (
                    not end or end >= last or end == previous.get(record.id)):
                version.contract_date_end = last
            employee._retail_leave_attendance()

    def _retail_unset_last_day(self):
        """Withdrawn after acceptance: the file has no end again, wherever the end is still the
        one acceptance wrote. Shifts already taken off the roster after the last day stay off;
        HR enters them again."""
        for record in self:
            employee = record.employee_id.sudo()
            last = record.last_working_day
            if employee.departure_date == last:
                employee.departure_date = False
            if employee.version_id.contract_date_end == last:
                employee.version_id.contract_date_end = False

    def action_clear(self):
        """Clause 27: HR signs that everything was handed back; the employee then leaves the
        active staff with the last working day as their departure date. Any HR officer: the five
        have the same rights, and hr.group_hr_manager holds nobody but the administrator."""
        if not self._is_hr():
            raise UserError(_("Clause 27: custody is cleared with HR."))
        for record in self:
            if record.state != 'accepted':
                raise UserError(_("Only an accepted resignation can be cleared."))
            if not record.custody_cleared:
                raise UserError(_(
                    "Clause 27: everything in the employee's custody is handed back before the "
                    "clearance. Still outstanding: %(items)s.", items=", ".join(
                        record.custody_ids.filtered(lambda c: not c.returned).mapped('name'))))
            record.sudo().write({'state': 'cleared', 'cleared_by': self.env.uid})
            record._retail_register_departure()
        return True

    def _retail_register_departure(self):
        """Leave through Odoo's own departure wizard, exactly as the archive button would.

        Writing the departure date alone left the contract open and the person active, so the
        next payroll run paid them a whole month after they had gone and the final one paid the
        full month rather than the days to the last one. The wizard ends the contract on the last
        working day and archives the employee, and whatever else a departure does elsewhere (the
        roster after the last day, the terminal numbers) follows from it.
        """
        self.ensure_one()
        reason = self.env.ref('hr.departure_resigned', raise_if_not_found=False) \
            or self.env['hr.departure.reason'].sudo().search([], limit=1)
        employees = self.employee_id
        self.env['hr.departure.wizard'].sudo().with_context(
            active_ids=employees.ids, employee_termination=True).create({
                'employee_ids': [(6, 0, employees.ids)],
                'departure_reason_id': reason.id,
                'departure_date': self.last_working_day,
                'departure_description': plaintext2html(self.reason or ''),
                'set_date_end': True,
            }).action_register_departure()

    def action_cancel(self):
        self.check_access('write')
        withdrawn = self.filtered(lambda r: r.state in ('draft', 'submitted', 'accepted'))
        accepted = withdrawn.filtered(lambda r: r.state == 'accepted')
        withdrawn.sudo().write({'state': 'cancelled'})
        accepted._retail_unset_last_day()
        return True


class RetailResignationCustody(models.Model):
    _name = 'retail.resignation.custody'
    _description = 'Custody to Hand Back'

    resignation_id = fields.Many2one('retail.resignation', required=True, ondelete='cascade')
    name = fields.Char(string="Item", required=True,
                       help="A document, a key, a device, a uniform, a till float...")
    returned = fields.Boolean()
    note = fields.Char()
