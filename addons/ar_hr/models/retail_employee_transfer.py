"""Moving an employee to another branch, and the branch every dated record belongs to
.

A transfer is recorded with the day it takes effect. Everything that happened before that day
stays with the branch it happened in: the old branch keeps the days that were worked in
it, the new one has only what came after, and last month's branch report does not
change because somebody moved this month. The employee keeps their code.

Before this, fourteen kinds of record copied the employee's CURRENT branch and followed every
change of it, so a transfer quietly moved a person's whole history to the new branch.

The branch somebody WORKED in on a day is _retail_department_on(day), and it is what judges
the day -- the shifts, the rest day, the policy of the branch they stood in:
  * no transfer on file: the employee's department, now as always -- and a department simply
    corrected on the form is a correction, so the history follows it;
  * on or after the last transfer: the current department;
  * before the first: the branch the first transfer moved them from;
  * between two: the branch the earlier one moved them to.

THE WHOLE MONTH GOES WITH THEM. The branch a dated record is FILED under -- its
day, its attendance, its deductions, everything a branch close counts or payroll groups by branch
-- is _retail_filed_department_on(day): the same rule, read from each transfer's filed_from
instead of its date. filed_from is fixed once, when the transfer is applied: the first day of the
financial month (21st to 20th) the transfer falls in, so somebody moved on the 10th has the whole
month in the new branch and none of it in the old one. A month already settled for them -- closed
for either branch, or paid -- never moves: then it is the first day of the next month that is
not, and the settled month keeps every record where it was closed. Stored rather than worked out
on each read, so that closing the month afterwards cannot move anything back.

COVERING ANOTHER BRANCH
is recorded beside the transfers, kind 'cover': the employee stays in their own branch and their
records stay there; the row only says where they covered, from when and until when, so their
history reads in one place. A cover never moves anything, so every rule above reads transfers only.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError


def _retail_site(department):
    """The branch a department is part of, or for head office and anything outside the branches,
    the top of its own tree: the unit a transfer moves between."""
    department = department.sudo()
    branch = department._retail_branch() if department else department
    if branch:
        return branch
    seen = set()
    while department.parent_id and department.id not in seen:
        seen.add(department.id)
        department = department.parent_id
    return department


class RetailEmployeeTransfer(models.Model):
    _name = 'retail.employee.transfer'
    _description = "Branch Transfer"
    _inherit = ['mail.thread']
    _order = 'date desc, id desc'
    _rec_name = 'employee_id'

    employee_id = fields.Many2one('hr.employee', required=True, index=True, ondelete='cascade',
                                  readonly=True)
    kind = fields.Selection(
        [('transfer', "Transfer"), ('cover', "Covering another branch")], required=True,
        default='transfer', readonly=True, index=True,
        help="A transfer moves the employee from its day on. Covering leaves them in their own "
             "branch and only records where they worked.")
    date_end = fields.Date(string="Until", readonly=True,
                           help="The last day of a cover; empty while it goes on.")
    from_department_id = fields.Many2one('hr.department', string="From", required=True,
                                         readonly=True)
    to_department_id = fields.Many2one('hr.department', string="To", required=True,
                                       readonly=True)
    date = fields.Date(string="Effective From", required=True, readonly=True, index=True,
                       help="The first day worked in the new branch.")
    filed_from = fields.Date(
        string="Month counted in the new branch from", readonly=True, copy=False,
        help="The first day whose attendance and deductions the new branch holds: the start of "
             "the financial month the transfer falls in, so the whole month is closed and paid in "
             "one branch. A month already closed or paid stays where it was.")
    reason = fields.Text(required=True, readonly=True)
    applied = fields.Boolean(readonly=True, copy=False,
                             help="The employee has moved. A transfer dated in the future waits "
                                  "for its day; the nightly job applies it.")
    recorded_by_id = fields.Many2one('res.users', string="Recorded By", readonly=True,
                                     default=lambda self: self.env.user)
    # What the row is, in a word the list can show. A cover with no end is somebody working in both.
    situation = fields.Selection(
        [('transfer', "Moved"), ('cover', "Covering"), ('both', "Works in both branches")],
        string="Situation", compute='_compute_situation')

    @api.depends('kind', 'date_end')
    def _compute_situation(self):
        for transfer in self:
            if transfer.kind == 'transfer':
                transfer.situation = 'transfer'
            else:
                transfer.situation = 'cover' if transfer.date_end else 'both'

    @api.model
    def action_retail_new(self):
        """The transfer screen from the list itself, for any employee."""
        action = self.env['ir.actions.act_window']._for_xml_id(
            'ar_hr.action_employee_transfer_wizard')
        action['context'] = {}
        return action

    def action_retail_end(self):
        """Stop covering, or working in, the other branch: today is the last day there."""
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("Transfers between branches are recorded by HR."))
        today = fields.Date.context_today(self)
        for transfer in self.filtered(lambda t: t.kind == 'cover' and not t.date_end):
            transfer.sudo().date_end = max(today, transfer.date)
            transfer.employee_id.sudo().message_post(body=_(
                "No longer works at %(branch)s from %(day)s, recorded by %(who)s.",
                branch=transfer.to_department_id.display_name, day=transfer.date_end,
                who=self.env.user.name))
        return True

    @api.constrains('employee_id', 'date')
    def _check_one_per_day(self):
        for transfer in self:
            if self.search_count([('id', '!=', transfer.id),
                                  ('employee_id', '=', transfer.employee_id.id),
                                  ('kind', '=', transfer.kind),
                                  ('date', '=', transfer.date)]):
                raise UserError(_("%(employee)s already has a transfer on %(date)s.",
                                  employee=transfer.employee_id.name, date=transfer.date))

    def _retail_apply(self):
        """Move the employee. Writing the department also moves them to the new branch's company
        (ar_branch_management) -- the same write a hand edit makes, flagged as a transfer."""
        for transfer in self.filtered(
                lambda t: t.kind == 'transfer' and not t.applied).sorted('date'):
            employee = transfer.employee_id.sudo()
            later = employee.retail_transfer_ids.filtered(
                lambda t: t.kind == 'transfer' and t.applied and t.date > transfer.date)
            if later:
                # Entered after a transfer of a later day: it takes its place in time instead. It
                # moves from the branch of its own day, the next one moves on from where it left
                # them, and today's branch stays the later one's.
                source = employee._retail_department_on(transfer.date)
                transfer.sudo().write({
                    'from_department_id': source.id,
                    'filed_from': self._retail_filing_start(
                        employee, source | transfer.to_department_id, transfer.date),
                    'applied': True})
                later.sorted('date')[0].from_department_id = transfer.to_department_id
            else:
                # Decided before the move, while nothing of this transfer is filed anywhere yet.
                filed_from = self._retail_filing_start(
                    employee, transfer.from_department_id | transfer.to_department_id,
                    transfer.date)
                employee.with_context(retail_transfer=True).write(
                    {'department_id': transfer.to_department_id.id})
                transfer.sudo().write({'applied': True, 'filed_from': filed_from})
            transfer.employee_id.sudo().message_post(body=_(
                "Transferred from %(old)s to %(new)s from %(date)s by %(who)s: %(reason)s",
                old=transfer.from_department_id.display_name,
                new=transfer.to_department_id.display_name, date=transfer.date,
                who=transfer.recorded_by_id.name, reason=transfer.reason))

    @api.model
    def _retail_filing_start(self, employee, departments, day):
        """The first day the new branch holds the records of a transfer of `day` between
        `departments` (the branch left and the branch joined): the first day of the financial month
        `day` falls in, or, when that month is already settled for them, of the first month after
        it that is not (see the module docstring)."""
        Company = self.env['res.company']
        start, end = Company._retail_financial_month(day)
        # A month not over yet is never closed, so this ends by today's month at the latest.
        for _month in range(240):
            if not self._retail_month_settled(employee, departments, start, end):
                break
            start, end = Company._retail_financial_month(end + timedelta(days=1))
        return start

    @api.model
    def _retail_month_settled(self, employee, departments, date_from, date_to):
        """Whether the month from `date_from` to `date_to` is final for `employee` in any of
        `departments`: nothing may be refiled out of it or into it. The modules that close or pay
        a month answer it (ar_attendance: a closed month close; ar_payroll: a confirmed payslip);
        here nothing does."""
        return False

    @api.model
    def _cron_apply_due_transfers(self):
        self.sudo().search([('kind', '=', 'transfer'), ('applied', '=', False),
                            ('date', '<=', self.env['res.company']._retail_today())]
                           )._retail_apply()


class HrEmployeeTransfer(models.Model):
    _inherit = 'hr.employee'

    retail_transfer_ids = fields.One2many(
        'retail.employee.transfer', 'employee_id', string="Branch Transfers",
        groups='hr.group_hr_user')

    def _retail_department_on(self, day):
        """The department this employee belonged to on `day`. See the module docstring."""
        self.ensure_one()
        employee = self.sudo()
        transfers = employee.retail_transfer_ids.filtered(
            lambda t: t.applied and t.kind == 'transfer').sorted('date')
        if not day or not transfers or day >= transfers[-1].date:
            return employee.department_id
        if day < transfers[0].date:
            return transfers[0].from_department_id
        return transfers.filtered(lambda t: t.date <= day)[-1].to_department_id

    def _retail_filed_department_on(self, day):
        """The department a record of `day` is filed under: the branch the employee ended that
        day's financial month in, unless the month was already settled when they moved.
        _retail_department_on, read from each transfer's filed_from. See the module
        docstring."""
        self.ensure_one()
        employee = self.sudo()
        transfers = employee.retail_transfer_ids.filtered(
            lambda t: t.applied and t.kind == 'transfer').sorted(
            lambda t: (t.filed_from or t.date, t.date, t.id))
        if not day or not transfers:
            return employee.department_id
        if day >= (transfers[-1].filed_from or transfers[-1].date):
            return employee.department_id
        if day < (transfers[0].filed_from or transfers[0].date):
            return transfers[0].from_department_id
        return transfers.filtered(lambda t: (t.filed_from or t.date) <= day)[-1].to_department_id

    def _retail_has_dated_history(self):
        """Whether anything dated is filed under this employee's branch -- attendance, rosters,
        deductions. The modules that keep such records answer it; here nothing does."""
        return False

    def write(self, vals):
        # The two keys count only from the transfer screen's own superuser write: a client could
        # otherwise send either one and move somebody's branch past the screen.
        keyed = self.env.su and (self.env.context.get('retail_transfer')
                                 or self.env.context.get('retail_department_correction'))
        if 'department_id' in vals and not keyed:
            # A move between sections of one branch (the tills to the aisles) is not a transfer.
            target = _retail_site(self.env['hr.department'].browse(vals['department_id']))
            moved = self.filtered(lambda e: e.department_id
                                  and _retail_site(e.department_id) != target)
            if moved and moved._retail_has_dated_history():
                raise UserError(_(
                    "%(employee)s already has attendance and other records in %(branch)s. Use "
                    "\"Transfer to Another Branch\" on their form: a transfer keeps the past in "
                    "the branch it happened in. If the branch was simply entered wrong, choose "
                    "\"Correction\" there instead.",
                    employee=moved[0].name, branch=moved[0].department_id.display_name))
        return super().write(vals)


class RetailDatedBranchMixin(models.AbstractModel):
    """A record filed under the branch its employee belonged to on its own date, not the one they
    are in today. The model names its date field in _retail_branch_date and declares
    department_id = fields.Many2one(compute='_compute_retail_dated_branch', store=True)."""
    _name = 'retail.dated.branch.mixin'
    _description = "Filed under the branch of its own date"

    _retail_branch_date = 'date'

    def _retail_branch_day(self):
        self.ensure_one()
        value = self[self._retail_branch_date]
        return fields.Date.to_date(value) if value else value

    def write(self, vals):
        result = super().write(vals)
        # Odoo checks the record rules on the record as it was, before the write. A branch could
        # create a draft in its own branch and then point it at somebody in another; checked again
        # as it now is, that move is refused and rolled back.
        if not self.env.su and {'employee_id', self._retail_branch_date} & set(vals):
            self.check_access('write')
        return result

    @api.depends(lambda self: ('employee_id', 'employee_id.department_id',
                               'employee_id.retail_transfer_ids.applied',
                               'employee_id.retail_transfer_ids.date',
                               'employee_id.retail_transfer_ids.filed_from',
                               self._retail_branch_date))
    def _compute_retail_dated_branch(self):
        # Filed by month: the branch the employee ended the month in holds the whole month, so it is
        # closed and paid in one branch.
        for record in self:
            employee = record.employee_id
            record.department_id = employee._retail_filed_department_on(
                record._retail_branch_day()) if employee else False


class RetailTransferWizard(models.TransientModel):
    """One screen for a branch change: moved for good,
    covering another branch for a while, or -- behind a small link -- a branch entered wrong."""
    _name = 'retail.employee.transfer.wizard'
    _description = "Transfer to Another Branch"

    # Picked on the screen when it is opened from the transfers list; fixed when it is opened
    # from an employee's file.
    employee_id = fields.Many2one('hr.employee', required=True)
    from_department_id = fields.Many2one(related='employee_id.department_id', string="From")
    # The two everyday answers on screen; the correction sits behind a small link
    # (action_correction), so nobody picks it by accident.
    move = fields.Selection(
        [('transfer', "Moved to another branch"), ('cover', "Covers another branch and comes back"),
         # Somebody working in more than one branch for good. A cover with no end: they stay in
         # their branch, and their scans on the other terminal count too.
         ('both', "Works in more than one branch")],
        required=True, default='transfer', string="What happened")
    kind = fields.Selection(
        [('transfer', "Moved to another branch"), ('cover', "Covers another branch and comes back"),
         ('correction', "Correction: the branch was entered wrong")],
        required=True, compute='_compute_kind', store=True, readonly=False, precompute=True,
        help="A transfer keeps everything before its day in the old branch. Covering leaves the "
             "employee in their branch. A correction moves the whole history, because it was "
             "never right.")
    # The branch is what HR picks, from the branches alone. The person keeps their section: the one
    # of the same name in the new branch, or the branch itself where it has none.
    site_ids = fields.Many2many('hr.department', string="Branches", compute='_compute_site_ids')
    to_branch_id = fields.Many2one('hr.department', string="New branch",
                                   domain="[('id', 'in', site_ids)]")
    to_department_id = fields.Many2one(
        'hr.department', string="To", required=True, compute='_compute_to_department_id',
        store=True, readonly=False, precompute=True)
    date = fields.Date(string="From Day", default=fields.Date.context_today)
    date_end = fields.Date(string="Until")
    reason = fields.Text(required=True)
    summary = fields.Char(compute='_compute_summary')

    @api.depends_context('uid')
    def _compute_site_ids(self):
        """Head office and every branch: the units a transfer moves between, never a section."""
        Department = self.env['hr.department']
        root = self.env.ref('ar_hr.branches_department', raise_if_not_found=False)
        sites = Department.search([('parent_id', '=', False)]) - root
        if root:
            sites |= Department.search([('parent_id', '=', root.id)])
        for wizard in self:
            wizard.site_ids = sites

    @api.depends('to_branch_id', 'from_department_id')
    def _compute_to_department_id(self):
        for wizard in self:
            branch = wizard.to_branch_id
            if not branch:
                continue
            section = wizard.from_department_id
            same = section and section != _retail_site(section) and self.env[
                'hr.department'].sudo().search([('id', 'child_of', branch.id),
                                                ('name', '=', section.name)], limit=1)
            wizard.to_department_id = same or branch

    @api.depends('move')
    def _compute_kind(self):
        for wizard in self:
            wizard.kind = 'cover' if wizard.move == 'both' else wizard.move

    @api.depends('kind', 'move', 'to_department_id', 'date', 'date_end', 'from_department_id')
    def _compute_summary(self):
        for wizard in self:
            old, new = wizard.from_department_id.name, wizard.to_department_id.name
            if not new:
                wizard.summary = False
            elif wizard.kind == 'transfer' and wizard.date:
                start = self.env['retail.employee.transfer']._retail_filing_start(
                    wizard.employee_id, wizard.from_department_id | wizard.to_department_id,
                    wizard.date) if wizard.employee_id else wizard.date
                if start < wizard.date:
                    wizard.summary = _(
                        "They work in %(new)s from %(day)s, and their whole month from %(start)s "
                        "moves there with them: it is closed and paid in %(new)s alone.",
                        day=wizard.date, start=start, new=new)
                else:
                    wizard.summary = _("Before %(day)s their attendance stays in %(old)s; from "
                                       "%(day)s it is in %(new)s.", day=start, old=old, new=new)
            elif wizard.kind == 'cover' and wizard.move == 'both':
                wizard.summary = _("They stay in %(old)s and work at %(new)s as well, with no end "
                                   "date: their scans on either branch's terminal count.",
                                   old=old, new=new)
            elif wizard.kind == 'cover':
                wizard.summary = _("They stay in %(old)s; the covering at %(new)s is kept in their "
                                   "history.", old=old, new=new)
            elif wizard.kind == 'correction':
                wizard.summary = _("Their whole history moves to %(new)s.", new=new)
            else:
                wizard.summary = False

    def action_correction(self):
        """The small link: the same screen, as a correction."""
        self.kind = 'correction'
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': _("Correct the Branch")}

    def action_confirm(self):
        self.ensure_one()
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("Transfers between branches are recorded by HR."))
        employee = self.employee_id
        if self.kind != 'cover' and self.to_department_id == employee.department_id:
            raise UserError(_("%(employee)s is already in %(branch)s.", employee=employee.name,
                              branch=self.to_department_id.display_name))
        if self.kind == 'correction':
            employee.with_context(retail_department_correction=True).sudo().write(
                {'department_id': self.to_department_id.id})
            employee.sudo().message_post(body=_(
                "Branch corrected from %(old)s to %(new)s by %(who)s, history included: "
                "%(reason)s", old=self.from_department_id.display_name,
                new=self.to_department_id.display_name, who=self.env.user.name,
                reason=self.reason))
            return {'type': 'ir.actions.act_window_close'}
        if not self.date:
            raise UserError(_("Say from which day the transfer takes effect."))
        if self.move == 'both':
            self.date_end = False
        if self.kind == 'cover' and self.date_end and self.date_end < self.date:
            raise UserError(_("The covering ends before it starts."))
        transfer = self.env['retail.employee.transfer'].sudo().create({
            'employee_id': employee.id, 'kind': self.kind,
            'from_department_id': employee.department_id.id,
            'to_department_id': self.to_department_id.id, 'date': self.date,
            'date_end': self.date_end if self.kind == 'cover' else False,
            'reason': self.reason, 'recorded_by_id': self.env.uid})
        if self.kind == 'cover':
            employee.sudo().message_post(body=_(
                "Covers %(branch)s from %(start)s%(end)s, recorded by %(who)s: %(reason)s",
                branch=self.to_department_id.display_name, start=self.date,
                end=_(" until %(day)s", day=self.date_end) if self.date_end else '',
                who=self.env.user.name, reason=self.reason))
        elif self.date <= fields.Date.context_today(self):
            transfer._retail_apply()
        return {'type': 'ir.actions.act_window_close'}
