"""A permission somebody actually asked for.

WHY THIS HAD TO EXIST BEFORE THE POLICY SWITCH COULD BE USED
============================================================
The lateness engine already knew about two permissions a month, and spent them AUTOMATICALLY: a
late arrival inside the limits was recorded as "covered by a permission" without anybody having
requested one. So the screen said sixteen permissions had been taken in three days at a branch
where not one had ever been submitted. That number was not wrong by accident -- there was nothing
for it to be right about.

branch.policy carried a permission_needs_request flag for exactly this, and it could not be
switched on, because with no request to find, every late arrival would have escalated straight to
a deduction. The flag was a door with no room behind it. This is the room.

The regulation has since settled the question the other way: a lateness spends the monthly balance
whether or not anybody asked, so the flag is gone. A request is now an alternative way of using the
same balance -- it is recorded on the day as requested -- not a condition of being covered.

WHAT A PERMISSION IS, AND WHAT IT IS NOT
========================================
It is a named person saying that a named employee may arrive late or leave early on a named day,
for a written reason. It is NOT a correction to the attendance: the scans stay exactly as the
terminal recorded them, and the day is still measured against the shift. All a permission changes
is whether the minutes outside the shift become a violation.

That separation is the one the whole module is built on. The punch is evidence, the day is a
judgement, and this is the paperwork the judgement is allowed to take into account.

WHY THERE IS NO APPROVAL STEP
===========================================
There used to be one: draft, submitted, approved by the employee's manager or the branch's. That
routing is gone at the owner's explicit request. A permission is the same kind of figure as the
automatic lateness deduction it shares a balance with -- both apply the monthly rule, neither is a
fresh judgement -- and asking a manager to approve one asks them to approve arithmetic. Recording a
permission now IS granting it: it reads 'approved' the moment it is created. 'refused' still exists,
for HR or the direct manager to undo one recorded by mistake, but nothing here checks who they are
beyond the record rules every other screen already applies.

WHY A PAST DATE IS ALLOWED
==========================
The rule arrives before the software does. Permissions granted verbally last week are real, and
refusing to record them would not make them stop having happened -- it would only mean the day
they cover reads as a violation forever. Recording one is an act with a name and a timestamp on
it, which is the control that matters here, not the date.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .day_memo import day_memo


class RetailAttendancePermission(models.Model):
    _name = 'retail.attendance.permission'
    _description = "Attendance Permission"
    _inherit = ['mail.thread', 'retail.dated.branch.mixin']
    _order = 'date desc, id desc'
    _retail_branch_date = 'date'

    # restrict: a permission took a lateness off somebody's pay; deleting the employee must not
    # take the record of it along (archiving is how people leave).
    employee_id = fields.Many2one(
        'hr.employee', string="Employee", required=True, index=True, tracking=True,
        ondelete='restrict')
    date = fields.Date(
        string="Day", required=True, index=True, tracking=True,
        help="The working day this permission covers.")
    kind = fields.Selection(
        [('late', "Arriving late"),
         ('early', "Leaving early"),
         ('both', "Both")],
        string="Kind", required=True, default='late', tracking=True)
    minutes = fields.Integer(
        string="Minutes Requested", tracking=True,
        help="How long the employee asked for. Left at zero it simply means a permission was "
             "granted, and the branch policy's own limit still applies.")
    reason = fields.Text(string="Reason", tracking=True)

    # 'requested' is the one exception to "recording is granting": somebody whose requests go to HR
    # (hr.employee._retail_requests_go_to_hr) asks for his own, and it waits for an HR officer. It
    # takes nothing off the day until then -- _approved_for only reads 'approved'.
    state = fields.Selection(
        [('requested', "Requested"),
         ('approved', "Approved"),
         ('refused', "Refused")],
        default='approved', required=True, tracking=True, string="Status")
    approved_by = fields.Many2one('res.users', string="Recorded By", readonly=True, copy=False)
    approved_on = fields.Datetime(string="Recorded On", readonly=True, copy=False)
    refusal_reason = fields.Text(string="Why Refused", tracking=True, copy=False)

    department_id = fields.Many2one(
        'hr.department', compute='_compute_retail_dated_branch', store=True, index=True,
        readonly=True, string='Department',
        help="The branch the employee belonged to on this record's own date, not the one they"
             " are in today: a transfer leaves the past where it happened.")

    # Owner's rule: whoever is recording a permission sees the balance before they save it, not
    # after. Live off employee_id and date so it updates before the record even exists yet, the same
    # way the monthly balance on the employee's own card does.
    retail_balance_before = fields.Integer(
        string="Balance Before This", compute='_compute_retail_balance',
        help="What is left of the monthly permission balance before this one is recorded.")
    retail_balance_after = fields.Integer(
        string="Balance After This", compute='_compute_retail_balance',
        help="What would be left after this permission is charged, at this branch's per-"
             "occurrence rate. An estimate while the day has not been judged yet -- the day "
             "itself decides the real charge once it is evaluated.")
    # One sentence rather than numbers stitched between snippets of view text: a fragment split
    # across a form field cannot be translated as a whole and reads wrong once the numbers push
    # an RTL sentence's words around it. The same fix as missing_punch_warning on the day model.
    retail_balance_sentence = fields.Char(
        string="Balance Before and After This", compute='_compute_retail_balance',
        help="What is left of the monthly balance before this permission, and what would be "
             "left after it -- see it before you save, not only after.")

    @api.depends('employee_id', 'date', 'minutes')
    def _compute_retail_balance(self):
        Day = self.env['retail.attendance.day'].sudo()
        for permission in self:
            if not (permission.employee_id and permission.date
                    and permission._retail_may_see_balance()):
                permission.retail_balance_before = permission.retail_balance_after = 0
                permission.retail_balance_sentence = ''
                continue
            # sudo: the policy is found through the employee's department, which lives on
            # hr.version, and the manager recording the permission cannot read that --
            # the form refused to open for the very person who records it.
            policy = permission.employee_id.sudo()._retail_policy()
            total = policy.permission_balance_minutes if policy else 0
            # By the minute, the day charges what it actually took, which is not known until it
            # happens; the minutes asked for are the best estimate there is.
            if policy and policy._retail_charges_actual_minutes(permission.date):
                charge = permission.minutes
            else:
                charge = policy.permission_charge_minutes if policy else 0
            used = Day._permission_minutes_used_in_month(permission.employee_id, permission.date)
            before = max(0, total - used)
            after = max(0, before - charge)
            permission.retail_balance_before = before
            permission.retail_balance_after = after
            permission.retail_balance_sentence = _(
                "%(before)s minutes left of the monthly balance before this one, and about "
                "%(after)s minutes left after it — see it before you save, not only after.",
                before=before, after=after)

    def _retail_may_see_balance(self):
        """The balance is read in sudo, and the form computes it for any employee typed into a
        new record: only somebody who may see that employee, or who records his permissions as
        his own or his direct manager, is shown it."""
        employee = self.employee_id
        if self.env.su or employee.has_access('read'):
            return True
        employee = employee.sudo()
        return self.env.user in (employee.user_id | employee.parent_id.user_id)

    _employee_date_unique = models.Constraint(
        'unique (employee_id, date)',
        "This employee already has a permission recorded for that day.")

    @api.depends('employee_id', 'date', 'kind')
    def _compute_display_name(self):
        kinds = dict(self._fields['kind'].selection)
        for permission in self:
            permission.display_name = '%s - %s - %s' % (
                permission.employee_id.name or '', permission.date or '',
                kinds.get(permission.kind, ''))

    @api.constrains('minutes')
    def _check_minutes(self):
        for permission in self:
            if permission.minutes < 0:
                raise ValidationError(_("Minutes cannot be negative."))

    # ------------------------------------------------------------------ what the engine asks

    @api.model
    def _approved_for(self, employee_ids, date_from, date_to):
        """{(employee_id, date): kind} for the approved permissions in a range.

        Read in one query for a whole rebuild: the day engine runs over months at a time, and a
        lookup per day would make recording a permission the slowest thing in the module.
        """
        return {key: kind for key, (kind, _minutes) in
                self._approved_with_minutes(employee_ids, date_from, date_to).items()}

    @api.model
    def _approved_with_minutes(self, employee_ids, date_from, date_to):
        """{(employee_id, date): (kind, minutes)}: _approved_for with the length asked for, from
        the same one query a rebuild keeps per employee."""
        memo = day_memo(self.env)
        employee_ids = list(employee_ids)
        if memo is not None and len(employee_ids) == 1:
            key = ('permissions', employee_ids[0])
            if key not in memo:
                memo[key] = {(row.employee_id.id, row.date): (row.kind, row.minutes)
                             for row in self.sudo().search([
                                 ('employee_id', '=', employee_ids[0]),
                                 ('state', '=', 'approved')])}
            return {(employee_id, day): granted
                    for (employee_id, day), granted in memo[key].items()
                    if date_from <= day <= date_to}
        rows = self.sudo().search([
            ('employee_id', 'in', employee_ids),
            ('date', '>=', date_from), ('date', '<=', date_to),
            ('state', '=', 'approved')])
        return {(row.employee_id.id, row.date): (row.kind, row.minutes) for row in rows}

    # ------------------------------------------------------------------ recording, and undoing it

    def action_refuse(self):
        """HR or the direct manager undoing one recorded by mistake -- not a decision, a correction.

        Open to whoever the record rules already let write to this permission (their own people,
        or HR); nothing here asks who specifically, because nobody is waiting on this one the way
        a request used to wait on its manager.
        """
        for permission in self:
            if not permission.refusal_reason:
                raise UserError(_(
                    "Say why it was refused. A refusal nobody can read is a deduction with no "
                    "explanation behind it."))
        self._retail_check_may_decide()
        self.sudo().write({'state': 'refused', 'approved_by': self.env.uid,
                           'approved_on': fields.Datetime.now()})

    def action_approve_request(self):
        """An HR officer granting a permission somebody asked HR for."""
        if not (self.env.su or self.env.user.has_group('hr.group_hr_user')):
            raise UserError(_("A requested permission is approved by HR."))
        requested = self.filtered(lambda p: p.state == 'requested')
        requested.check_access('write')
        requested.sudo().write({'state': 'approved', 'approved_by': self.env.uid,
                                'approved_on': fields.Datetime.now()})
        return True

    def action_reset_to_approved(self):
        """Undoing a refusal recorded by mistake."""
        self._retail_check_may_decide()
        self.sudo().write({'state': 'approved', 'approved_by': self.env.uid,
                           'approved_on': fields.Datetime.now(), 'refusal_reason': False})

    # The status and who recorded it change through the buttons above only: written directly, a
    # manager approved a request routed to HR and put somebody else's name on it.
    _RETAIL_DECISION_FIELDS = ('state', 'approved_by', 'approved_on')

    def _retail_check_may_decide(self):
        """Who may refuse or reinstate: whoever the record rules let write it and who decides
        the person's permissions -- except that somebody whose requests go to HR is HR's alone."""
        if self.env.su:
            return
        self.check_access('write')
        self._retail_check_not_own(self.employee_id)
        self._retail_check_decider(self.employee_id)
        if not self.env.user.has_group('hr.group_hr_user') and any(
                employee._retail_requests_go_to_hr() for employee in self.employee_id.sudo()):
            raise UserError(_("This person's permissions are decided by HR."))

    def _rebuild_days(self):
        """Recording, refusing, reinstating, moving or deleting a permission changes the day it
        covers, so that day is judged again.

        Without this the record and the deduction disagree until the next cron, and the person who
        just refused it sees nothing happen -- which reads as the button being broken. The days
        after it in the month too: the balance it spent or gave back is theirs as well.
        """
        self._retail_rejudge(self._retail_counted_days())

    def _retail_counted_days(self):
        """{(employee, date)} of these permissions that count on their day today."""
        return {(permission.employee_id, permission.date) for permission in self
                if permission.state == 'approved' and permission.employee_id and permission.date}

    def _retail_rejudge(self, days):
        # Every change that moves a day -- recording, approving, refusing, reinstating, moving,
        # deleting -- comes through here. The rebuild leaves a closed month alone, so in one the
        # permission was saved as approved while the lateness it excused stayed on the payslip, with
        # nothing said. It is kept, and HR is told to settle the closed day on the next payslip.
        Close = self.env['retail.attendance.month.close']
        locked = {}
        for employee, day in days:
            if Close._retail_locked_days(employee, [day]):
                locked.setdefault(employee, set()).add(day)
        for employee, closed in locked.items():
            record = self.filtered(lambda p, e=employee: p.employee_id == e)[:1] or self[:1]
            if record.exists():
                Close._retail_tell_hr_closed_change(record, employee, closed, _("A permission"))
        Day = self.env['retail.attendance.day']
        for employee, day in days:
            Day._retail_rejudge_from(employee, day)

    # Who may record a permission for themselves: nobody below these. A permission is approved the
    # moment it is recorded and takes a lateness off the day, so recording one's own was a deduction
    # the employee cancelled for themselves -- every internal user may write this model, for the
    # people who report to them.
    _SELF_RECORD_GROUPS = ('hr.group_hr_user', 'ar_hr.group_operations_manager')

    def _retail_check_not_own(self, employees):
        if self.env.su or any(self.env.user.has_group(g) for g in self._SELF_RECORD_GROUPS):
            return
        if self.env.user in employees.sudo().user_id:
            own = employees.sudo().filtered(lambda e: e.user_id == self.env.user)
            if any(employee._retail_requests_go_to_hr() for employee in own):
                raise UserError(_(
                    "Your permission is with HR now; HR approves or refuses it, and it can no "
                    "longer be changed from here."))
            raise UserError(_(
                "A permission for yourself is recorded by your own manager or HR, not by you."))

    def _retail_check_decider(self, employees):
        """Recording a permission is deciding it, so it belongs to whoever decides the person's
        requests (hr.employee._retail_request_decider: the direct manager at head office) --
        and to HR, who decides for every branch.

        The record rules let any direct supervisor write their reports' permissions, so a shift
        supervisor could excuse a cashier's lateness that only HR may excuse.
        """
        user = self.env.user
        if self.env.su or user.has_group('hr.group_hr_user'):
            return
        for employee in employees.sudo():
            if employee.user_id == user and any(user.has_group(g)
                                                for g in self._SELF_RECORD_GROUPS):
                continue
            decider = employee._retail_request_decider()
            if decider and decider.user_id == user:
                continue
            raise UserError(_(
                "A permission for %(employee)s is recorded by %(decider)s, who decides their "
                "requests.", employee=employee.name,
                decider=decider.name if decider else _("HR")))

    def write(self, vals):
        if not self.env.su:
            touched = [name for name in self._RETAIL_DECISION_FIELDS if name in vals]
            if touched:
                raise UserError(_(
                    "A permission's status changes through its own buttons, not by editing it."))
        employees = self.employee_id
        if vals.get('employee_id'):
            employees |= self.env['hr.employee'].browse(vals['employee_id'])
        self._retail_check_not_own(employees)
        # The day it counted on before and the one it counts on after, both judged again now: an
        # approved permission moved to another day, or refused, left the old day excused and the
        # new one deducted until the nightly run.
        judged = self._RETAIL_JUDGED_FIELDS.intersection(vals)
        before = self._retail_counted_days() if judged else set()
        # After the write, so another branch's permission is refused by the record rules first,
        # as it always was; the refusal still undoes the write with the transaction.
        result = super().write(vals)
        self._retail_check_decider(employees)
        if judged:
            self._retail_rejudge(before | self._retail_counted_days())
        return result

    # What the day engine reads off a permission (_approved_for): a change to any of them moves
    # the day's judgement.
    _RETAIL_JUDGED_FIELDS = frozenset(('employee_id', 'date', 'kind', 'state'))

    def unlink(self):
        counted = self._retail_counted_days()
        result = super().unlink()
        self._retail_rejudge(counted)
        return result

    def _retail_own_request_to_hr(self, values):
        """True when these values are somebody asking for his own permission, and HR decides
        his requests: the one case where a person may put a permission on himself, as a request
        that counts for nothing until HR approves it."""
        if self.env.su or any(self.env.user.has_group(g) for g in self._SELF_RECORD_GROUPS):
            return False
        employee = self.env['hr.employee'].browse(values.get('employee_id')).sudo()
        return bool(employee and employee.user_id == self.env.user
                    and employee._retail_requests_go_to_hr())

    # Who "Permissions and Errands" opens the team screen for: exactly who had that menu before "My
    # Permissions and Errands" was folded into it. The General Manager too: he reads every
    # permission and errand already, and found only his own here.
    _TEAM_SCREEN_GROUPS = ('hr.group_hr_user', 'ar_hr.group_operations_manager',
                           'ar_hr.group_ceo')

    @api.model
    def _retail_entry_action(self):
        """The screen behind the one "Permissions and Errands" menu, for the user opening it."""
        team = any(self.env.user.has_group(group) for group in self._TEAM_SCREEN_GROUPS)
        return self.env['ir.actions.act_window']._for_xml_id(
            'ar_attendance.action_attendance_permission' if team
            else 'ar_attendance.action_my_attendance_permission')

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        # The employee's own "My Permissions and Errands" screen: what he asks for is his own.
        if (self.env.context.get('retail_my_request') and 'employee_id' in fields_list
                and not values.get('employee_id')):
            values['employee_id'] = self.env.user.employee_id.id
        return values

    @api.model_create_multi
    def create(self, vals_list):
        requests = [self._retail_own_request_to_hr(values) for values in vals_list]
        employees = self.env['hr.employee'].browse(
            [values['employee_id'] for values, request in zip(vals_list, requests)
             if values.get('employee_id') and not request])
        self._retail_check_not_own(employees)
        for values, request in zip(vals_list, requests):
            if self.env.su:
                if request:
                    values.update(state='requested', approved_by=False, approved_on=False)
                values.setdefault('approved_by', self.env.uid)
                values.setdefault('approved_on', fields.Datetime.now())
                continue
            # Recording is granting, by the person recording: never a status or a name sent in.
            values.update(state='requested' if request else 'approved',
                          approved_by=False if request else self.env.uid,
                          approved_on=False if request else fields.Datetime.now())
        permissions = super().create(vals_list)
        self._retail_check_decider(employees)
        permissions.filtered(lambda p: p.state == 'approved')._rebuild_days()
        permissions.filtered(lambda p: p.state == 'requested')._retail_tell_hr()
        return permissions

    def _retail_tell_hr(self):
        Board = self.env['retail.task.board']
        for permission in self:
            body = _("%(employee)s asks HR for a permission (%(kind)s) on %(date)s.",
                     employee=permission.employee_id.name,
                     kind=dict(self._fields['kind']._description_selection(self.env)).get(
                         permission.kind, ''),
                     date=permission.date)
            Board._retail_tell_hr(_("Retail Chain · a request for HR"), body,
                                      'permission_requests')
