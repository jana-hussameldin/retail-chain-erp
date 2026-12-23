from collections import defaultdict

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from ..models.retail_overtime import OVERTIME_MONEY_READERS


class RetailMonthCloseFix(models.TransientModel):
    """«حلّ مشاكل قفل الشهر»: what still holds a month back, settled from one screen.

    It decides nothing by itself. Every row is decided through its record's own button method --
    the overtime's action_overtime_approve, the absence's action_approve, the deduction's approval
    step -- so who may decide what, the reason a refusal needs and nobody deciding their own are
    the rules those methods already hold. The screen gathers the rows, greys out the ones the
    person looking cannot decide, and keeps whoever holds them a reminder away.

    Each module adds the rows of its own step: overtime here, absences in ar_leave, deductions,
    advances and violations in ar_payroll. After every click the screen is opened again and read
    afresh from the records, so it never shows what was true before the click.

    Made on the server and opened saved: the web client refuses a row's button on rows it has
    not saved yet, and every decision here is a row's button.
    The error refusing the close cannot make it -- its transaction is rolled back -- so its button
    runs a server action that does, at the moment it is pressed.
    """
    _name = 'retail.month.close.fix'
    _description = 'Settle What Holds the Month Close'

    close_id = fields.Many2one('retail.attendance.month.close', required=True,
                               ondelete='cascade')
    department_id = fields.Many2one(related='close_id.department_id', string="Branch")
    date_from = fields.Date(related='close_id.date_from')
    date_to = fields.Date(related='close_id.date_to')
    close_state = fields.Selection(related='close_id.state')
    # Not related: a related field reads through sudo, and under sudo everybody closes.
    user_closes = fields.Boolean(compute='_compute_user_closes')
    month_over = fields.Boolean(related='close_id.retail_month_over')
    # What the last click did, in the screen opened after it.
    notice = fields.Text(readonly=True)

    overtime_line_ids = fields.One2many('retail.month.close.fix.overtime', 'wizard_id',
                                        string="Overtime")
    overtime_reason = fields.Char(string="Reason for refusing overtime")
    overtime_select_all = fields.Boolean(string="Select all overtime", default=True)

    overtime_count = fields.Integer(compute='_compute_counts')
    unmatched_count = fields.Integer(compute='_compute_counts')
    forgotten_count = fields.Integer(compute='_compute_counts')
    # What the close itself refuses to pass (the red ones); the rest hold the payslips or only
    # warn, and the month closes over them.
    blocking_count = fields.Integer(compute='_compute_counts')
    # Whole sentences, never a number between two fragments: a clause ending in a figure
    # reorders in right-to-left (the rule recorded on the close's missing_punch_warning).
    blocking_label = fields.Char(compute='_compute_counts')
    heading = fields.Char(compute='_compute_heading')

    @api.depends('close_id')
    def _compute_heading(self):
        for wizard in self:
            close = wizard.close_id.sudo()
            if not close:
                wizard.heading = False
                continue
            wizard.heading = _(
                "%(scope)s · from %(start)s to %(end)s",
                scope=close.department_id.with_context(hierarchical_naming=False).display_name
                or _("All branches"),
                start=format_date(self.env, close.date_from, date_format='dd/MM/yyyy'),
                end=format_date(self.env, close.date_to, date_format='dd/MM/yyyy'))

    @api.depends_context('uid')
    def _compute_user_closes(self):
        closes = self.env['retail.attendance.month.close']._retail_gm_closes()
        for wizard in self:
            wizard.user_closes = closes

    @api.depends('close_id')
    def _compute_counts(self):
        for wizard in self:
            close = wizard.close_id.sudo()
            if not close:
                wizard.update({'overtime_count': 0, 'unmatched_count': 0, 'forgotten_count': 0,
                               'blocking_count': 0, 'blocking_label': False})
                continue
            wizard.overtime_count = self.env['hr.attendance'].sudo().search_count(
                close._retail_pending_overtime_domain())
            wizard.unmatched_count = close.unmatched_punch_count
            wizard.forgotten_count = close.missing_punch_day_count
            wizard.blocking_count = wizard._retail_fix_blocking()
            wizard.blocking_label = _(
                "%(count)s still hold the close", count=wizard.blocking_count) \
                if wizard.blocking_count else False

    def _retail_fix_blocking(self):
        """How many rows the close refuses to pass. Each module adds its own red step. Not the
        overtime: the close refuses what is left of it."""
        self.ensure_one()
        return 0

    # ------------------------------------------------------------------ the rows

    @api.model
    def _retail_fix_kinds(self):
        """The kinds of row on the screen. A kind's rows live in `<kind>_line_ids`, the reason a
        refusal of them gives in `<kind>_reason`, and its «select all» in `<kind>_select_all`."""
        return ['overtime']

    @api.model
    def _retail_fix_rows(self, close):
        """{kind: [line values]} of what waits in the close. Each module adds its own kind."""
        attendances = self.env['hr.attendance'].sudo().search(
            close._retail_pending_overtime_domain(), order='retail_shift_day, id')
        return {'overtime': [{'attendance_id': attendance.id} for attendance in attendances]}

    @api.onchange('overtime_select_all')
    def _onchange_overtime_select_all(self):
        self._retail_fix_select_all('overtime')

    def _retail_fix_select_all(self, kind):
        ticked = self['%s_select_all' % kind]
        for line in self['%s_line_ids' % kind]:
            line.selected = ticked and bool(line.decide)

    # ------------------------------------------------------------------ opening it

    @api.model
    def _retail_fix_action(self, close, notice=None):
        """The screen on `close`, made now from what waits in it, and opened."""
        close.check_access('read')
        rows = self._retail_fix_rows(close)
        values = {'close_id': close.id, 'notice': notice or False}
        for kind in self._retail_fix_kinds():
            values['%s_line_ids' % kind] = [Command.create(row) for row in rows.get(kind, [])]
        return {
            'type': 'ir.actions.act_window',
            'name': _("Settle what holds the month"),
            'res_model': self._name,
            'res_id': self.create(values).id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'dialog_size': 'extra-large'},
        }

    @api.model
    def _retail_fix_open_asked(self):
        """The server action behind the close error's button: the close it names, opened."""
        close = self.env['retail.attendance.month.close'].browse(
            self.env.context.get('retail_fix_close_id')).exists()
        if not close:
            raise UserError(_("This month close no longer exists."))
        return self._retail_fix_action(close)

    def _retail_fix_reopen(self, notice=None):
        self.ensure_one()
        return self._retail_fix_action(self.close_id, notice)

    def _retail_fix_kind_of(self):
        kind = self.env.context.get('retail_fix_kind')
        if kind not in self._retail_fix_kinds():
            raise UserError(_("Choose which list the button is for."))
        return kind

    # ------------------------------------------------------------------ deciding

    def _retail_fix_run(self, lines, verb):
        """Decide each row through its record's own method, one at a time: a row the rules refuse
        (your own hours, a role you do not hold) is told back and leaves the others decided."""
        self.ensure_one()
        reason = False
        if verb == 'refuse':
            reason = (self['%s_reason' % lines._fix_kind] or '').strip()
            if not reason:
                raise UserError(_(
                    "Write the reason for refusing in the box above the list, then press Refuse. "
                    "The employee will ask why."))
        done, failed = 0, []
        for line in lines:
            try:
                with self.env.cr.savepoint():
                    if verb == 'refuse':
                        line._fix_refuse(reason)
                    else:
                        line._fix_approve()
                done += 1
            except UserError as error:
                failed.append("- %s: %s" % (line._fix_label(), error.args[0]))
        if not done and len(failed) == 1:
            # One row and the rules said no: the rule's own words, as the record's button says.
            raise UserError(failed[0][2:])
        notice = [_("%(count)s done.", count=done)] if done else []
        if failed:
            notice.append(_("%(count)s could not be done:", count=len(failed)))
            notice.extend(failed)
        return self._retail_fix_reopen("\n".join(notice))

    def _retail_fix_remind(self, lines):
        """Tell whoever holds these rows, one message each, counting what waits on them."""
        self.ensure_one()
        waiting = defaultdict(int)
        for line in lines:
            for user in line._fix_recipients() - self.env.user:
                waiting[user, line._fix_push_action()] += 1
        if not waiting:
            raise UserError(_("Nobody else holds these, so there is nobody to remind."))
        Board = self.env['retail.task.board'].sudo()
        period = self.close_id.sudo().display_name
        for (user, action), count in waiting.items():
            body = lines._fix_reminder(count, period)
            Board._retail_chat(user, body, push={
                'title': _("Retail Chain · the month is waiting"), 'body': body,
                'action': action})
        names = ", ".join(sorted({user.name for user, _action in waiting}))
        return self._retail_fix_reopen(_("Reminder sent to %(names)s.", names=names))

    def _retail_fix_picked(self, kind):
        return self['%s_line_ids' % kind].filtered(lambda line: line.selected and line.decide)

    def action_fix_approve(self):
        lines = self._retail_fix_picked(self._retail_fix_kind_of())
        if not lines:
            raise UserError(_("Tick the rows to approve first."))
        return self._retail_fix_run(lines, 'approve')

    def action_fix_refuse(self):
        kind = self._retail_fix_kind_of()
        lines = self['%s_line_ids' % kind].filtered(lambda line: line.selected and line.may_refuse)
        if not lines:
            raise UserError(_("Tick the rows to refuse first."))
        return self._retail_fix_run(lines, 'refuse')

    def action_fix_remind(self):
        kind = self._retail_fix_kind_of()
        others = self['%s_line_ids' % kind].filtered(lambda line: not line.decide)
        if not others:
            raise UserError(_("Every row here is yours to decide: there is nobody to remind."))
        return self._retail_fix_remind(others)

    def action_fix_refresh(self):
        return self._retail_fix_reopen()

    # ------------------------------------------------------------------ the rows opened elsewhere

    def action_fix_open_forgotten(self):
        return self.close_id.action_view_missing_punch_days()

    def action_fix_open_unmatched(self):
        return self.close_id.action_view_unmatched_punches()

    # ------------------------------------------------------------------ closing

    def action_fix_close_month(self):
        """The close's own buttons, so the month closes -- or goes to the General Manager --
        exactly as from its form, with every check of action_close behind it."""
        self.ensure_one()
        close = self.close_id
        if close.state == 'to_approve':
            result = close.action_retail_gm_approve()
        else:
            result = close.action_close()
        # The close's own warning when it held, such as the absences its last recalculation opened.
        if isinstance(result, dict):
            return result
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}


class RetailMonthCloseFixLine(models.AbstractModel):
    """One row of the screen: a record still waiting, and what the person looking may do with it.

    `decide` and `may_refuse` only choose which buttons the row shows; the record's own method
    decides whether the click is allowed, every time."""
    _name = 'retail.month.close.fix.line'
    _description = 'A Row of the Month Close Screen'
    _fix_kind = None
    _fix_reminder_action = None

    wizard_id = fields.Many2one('retail.month.close.fix', required=True, ondelete='cascade')
    selected = fields.Boolean(compute='_compute_selected', store=True, readonly=False)
    employee_id = fields.Many2one('hr.employee', compute='_compute_fix_line', string="Employee")
    day = fields.Date(compute='_compute_fix_line', string="Day")
    holder = fields.Char(compute='_compute_fix_line', string="Waiting for")
    decide = fields.Selection(
        [('approve', "Approve")], compute='_compute_fix_line',
        help="What the person looking may do with the row. Empty: it is not theirs to decide.")
    may_refuse = fields.Boolean(compute='_compute_fix_line')
    note = fields.Char(compute='_compute_fix_line', string="Why not you")

    def _compute_fix_line(self):
        raise NotImplementedError

    def _compute_selected(self):
        for line in self:
            line.selected = bool(line.decide)

    def _fix_label(self):
        self.ensure_one()
        return "%s, %s" % (self.employee_id.sudo().name or '', self.day or '')

    def _fix_approve(self):
        raise NotImplementedError

    def _fix_refuse(self, reason):
        raise NotImplementedError

    def _fix_recipients(self):
        """The people the row waits on now."""
        return self.env['res.users']

    def _fix_push_action(self):
        """The screen a reminder's phone notification opens for whoever holds the row."""
        self.ensure_one()
        return self._fix_reminder_action

    def _fix_reminder(self, count, period):
        raise NotImplementedError

    def action_fix_line_approve(self):
        self.ensure_one()
        return self.wizard_id._retail_fix_run(self, 'approve')

    def action_fix_line_refuse(self):
        self.ensure_one()
        return self.wizard_id._retail_fix_run(self, 'refuse')

    def action_fix_line_remind(self):
        self.ensure_one()
        return self.wizard_id._retail_fix_remind(self)


class RetailMonthCloseFixOvertime(models.TransientModel):
    _name = 'retail.month.close.fix.overtime'
    _inherit = 'retail.month.close.fix.line'
    _description = 'Overtime Holding the Month Close'
    _fix_kind = 'overtime'
    _fix_reminder_action = 'ar_attendance.action_overtime_approvals'

    attendance_id = fields.Many2one('hr.attendance', required=True, ondelete='cascade')
    hours = fields.Float(compute='_compute_fix_line', string="Hours")
    amount = fields.Float(compute='_compute_amount', string="Amount", digits=(16, 2),
                          groups=OVERTIME_MONEY_READERS)

    @api.depends('attendance_id')
    def _compute_selected(self):
        super()._compute_selected()

    @api.depends('attendance_id')
    def _compute_amount(self):
        for line in self:
            line.amount = line.attendance_id.sudo().retail_overtime_amount

    @api.depends_context('uid')
    @api.depends('attendance_id')
    def _compute_fix_line(self):
        user = self.env.user
        Attendance = self.env['hr.attendance']
        decider = Attendance._retail_overtime_decides()
        states = dict(Attendance._fields['retail_overtime_state']._description_selection(
            self.env))
        for line in self:
            attendance = line.attendance_id.sudo()
            state = attendance.retail_overtime_state
            own = bool(attendance.employee_id.user_id) and attendance.employee_id.user_id == user
            proposer = attendance.retail_overtime_proposed_by == user
            decide, note = False, False
            if decider and not own and not proposer:
                decide = 'approve'
            elif own:
                note = _("Your own hours: somebody else decides them.")
            elif proposer:
                note = _("You put these forward: somebody else approves them.")
            else:
                note = _("Not yours to decide.")
            line.update({
                'employee_id': attendance.employee_id,
                'day': attendance.retail_shift_day,
                'hours': attendance.retail_overtime_hours,
                'holder': states.get(state, False),
                'decide': decide,
                # Refusing is the decider's alone, and never on hours he cannot approve either.
                'may_refuse': bool(decide),
                'note': note,
            })

    def _fix_approve(self):
        self.ensure_one()
        self.attendance_id.action_overtime_approve()

    def _fix_refuse(self, reason):
        self.ensure_one()
        # The refusal wizard's own method, so the refusal is the same act as from the record.
        self.env['retail.overtime.refusal.wizard'].create({
            'attendance_ids': [Command.set(self.attendance_id.ids)], 'reason': reason,
        }).action_refuse()

    def _fix_recipients(self):
        self.ensure_one()
        attendance = self.attendance_id.sudo()
        Users = self.env['res.users']
        # Every undecided day is the General Manager's: the branches have no step, and the
        # operations manager who confirmed the put-forward ones has left.
        return Users._retail_general_managers() \
            or self.env['retail.task.board']._retail_hr_officers()

    def _fix_reminder(self, count, period):
        return _("%(who)s reminds you: %(count)s overtime request(s) in %(period)s wait for "
                 "you. The month cannot close until each is approved or refused.",
                 who=self.env.user.name, count=count, period=period)
