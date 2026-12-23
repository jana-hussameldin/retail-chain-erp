from babel.dates import format_date
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.tools.misc import babel_locale_parse

from .retail_attendance_day import LATE_ARRIVAL_DOMAIN, LATE_DAY_DOMAIN


# The scans the board's own tab shows; the button above it opens every one.
PUNCHES_SHOWN = 200

class RetailAttendanceCycleBoard(models.Model):
    """One financial month (21st to 20th), optionally scoped to a branch: the punches, the
    lateness and deductions, and the forgotten punches it holds, with a click to each list.

    WHY THIS EXISTS RATHER THAN A FILTER ON THE THREE LISTS THEMSELVES
    -------------------------------------------------------------------
    Owner's request: every attendance screen should show which financial month it is
    looking at, with one click either side to move to the neighbouring month. The three screens
    this covers -- Device Punches, Lateness and Deductions, Forgotten Punches -- are plain lists
    with no room of their own for a month header or a "was this month closed" answer, and turning
    a stock list view's search bar into a paged calendar would be a front-end component with no
    precedent in this addon. A board record, like the payslip and the monthly close already use
    for the same owner's rule today, gives the header and the two arrows a home and reuses the
    exact pattern rather than inventing a second one.

    Deliberately its own model rather than a reuse of retail.attendance.month.close: that
    model's whole reason to exist is the CLOSE action, gated to the HR Manager, and its menu was
    hidden from this app specifically to stop it reading as the everyday screen.
    Reusing it here would undo that call. This model only ever counts and points elsewhere; it has
    no state and nothing it can lock.
    """
    _name = 'retail.attendance.cycle.board'
    _description = 'Attendance Cycle Board'
    _order = 'date_from desc, id desc'
    _rec_name = 'display_name'

    date_from = fields.Date(
        required=True, index=True,
        default=lambda self: self.env.company._retail_financial_month()[0])
    date_to = fields.Date(
        required=True,
        default=lambda self: self.env.company._retail_financial_month()[1])
    # Optional, like the monthly close's own department_id: empty means the whole company, and a
    # branch filters itself and everything under it. `_retail_branches_domain` is the one
    # place that lists what a branch is, shared with the roster and shift-assignment wizards.
    department_id = fields.Many2one(
        'hr.department', string="Branch", ondelete='restrict',
        domain=lambda self: self.env['hr.department']._retail_branches_domain())
    # One person's month: pick an employee and the board, its title and its three tabs narrow to
    # them.
    employee_id = fields.Many2one('hr.employee', string="Employee", ondelete='cascade')
    heading = fields.Char(compute='_compute_heading')
    scope_label = fields.Char(compute='_compute_heading')
    month_label = fields.Char(compute='_compute_heading')
    late_minutes_total = fields.Integer(compute='_compute_totals', string="Minutes Late")
    deduction_days_total = fields.Float(compute='_compute_totals', string="Days Deducted")
    absent_total = fields.Integer(compute='_compute_totals', string="Days Absent")
    late_day_total = fields.Integer(compute='_compute_totals', string="Late Days")
    forgotten_total = fields.Integer(compute='_compute_totals', string="Forgotten Punches in the Month")
    warning_total = fields.Integer(compute='_compute_totals', string="Warnings")
    department_scope_ids = fields.Many2many(
        'hr.department', 'retail_cycle_board_department_rel', 'board_id', 'department_id',
        compute='_compute_department_scope_ids', store=True)

    punch_count = fields.Integer(compute='_compute_counts')
    exception_count = fields.Integer(compute='_compute_counts', string="Lateness and Deductions")
    forgotten_count = fields.Integer(compute='_compute_counts', string="Forgotten Punches")

    # Non-stored and computed straight from the same domains the stat buttons open, so the board can
    # show the rows themselves -- not just their count -- without a second screen. Owner's rule: the
    # month header and the two arrows belong ON the screen the deductions are read from, not one
    # click away from it.
    exception_day_ids = fields.Many2many(
        'retail.attendance.day', compute='_compute_exception_day_ids',
        string="Lateness and Deductions")
    forgotten_day_ids = fields.Many2many(
        'retail.attendance.day', compute='_compute_exception_day_ids',
        string="Forgotten Punches")
    punch_ids = fields.Many2many(
        'retail.attendance.punch', compute='_compute_exception_day_ids', string="Punches")

    # No uniqueness on (month, branch) any more: the branch and the employee are filters the
    # viewer changes in place, and two people looking at the same month must not collide on
    # saving. Moving between months finds the board with the same filters, or makes one.

    @api.depends('department_id')
    def _compute_department_scope_ids(self):
        for board in self:
            if board.department_id:
                board.department_scope_ids = board.department_id._retail_subtree()
            else:
                board.department_scope_ids = False

    @api.depends('date_from', 'date_to', 'department_id')
    def _compute_display_name(self):
        for board in self:
            scope = board.department_id.name or _("All branches")
            board.display_name = "%s - %s (%s)" % (
                board.date_from or '', board.date_to or '', scope)

    @api.depends('date_from', 'date_to', 'department_id', 'employee_id')
    @api.depends_context('lang')
    def _compute_heading(self):
        locale = babel_locale_parse(self.env.lang or 'en_US')
        current = self.env.company._retail_financial_month()[0]
        for board in self:
            if not (board.date_from and board.date_to):
                board.heading = board.scope_label = board.month_label = False
                continue
            board.heading = "%s - %s" % (
                format_date(board.date_from, 'd MMMM', locale=locale),
                format_date(board.date_to, 'd MMMM y', locale=locale))
            parts = [board.department_id.name or _("All branches")]
            if board.employee_id:
                parts.append(board.employee_id.name)
            board.scope_label = " / ".join(parts)
            if board.date_from == current:
                board.month_label = _("Current month")
            elif board.date_from == current - relativedelta(months=1):
                board.month_label = _("Previous month")
            else:
                board.month_label = False

    @api.depends('date_from', 'date_to', 'department_scope_ids', 'employee_id')
    def _compute_totals(self):
        Day = self.env['retail.attendance.day']
        for board in self:
            if not board.date_from:
                board.update({'late_minutes_total': 0, 'deduction_days_total': 0,
                              'absent_total': 0, 'late_day_total': 0, 'forgotten_total': 0,
                              'warning_total': 0})
                continue
            # Every day of the month, not only the late ones: the days deducted include the
            # absences and the forgotten punches, which the lateness tab no longer lists.
            days = Day.search([('date', '>=', board.date_from), ('date', '<=', board.date_to)]
                              + board._employee_domain())
            totals = Day._retail_ladder_totals(days)
            board.update({
                # Minutes late are the late arrivals' minutes, as the dashboard, the analytics and
                # the month summary count them: a day on the ladder for leaving early carried
                # minutes that were inside the grace into this one figure only.
                'late_minutes_total': sum(days.filtered_domain(LATE_ARRIVAL_DOMAIN)
                                          .mapped('late_minutes')),
                'deduction_days_total': totals['deduction_days'],
                'absent_total': totals['absent'],
                'late_day_total': totals['late_days'],
                'forgotten_total': totals['forgotten'],
                'warning_total': totals['warnings'],
            })

    def _employee_domain(self):
        self.ensure_one()
        if self.employee_id:
            return [('employee_id', '=', self.employee_id.id)]
        if not self.department_id:
            return []
        return [('department_id', 'in', self.department_scope_ids.ids)]

    @api.depends('date_from', 'date_to', 'department_scope_ids', 'employee_id')
    def _compute_counts(self):
        for board in self:
            if not board.date_from:
                board.punch_count = board.exception_count = board.forgotten_count = 0
                continue
            # Counted, not loaded: the list of boards loaded every scan of every month only to count
            # them. As the viewer, like the records below.
            board.punch_count = self.env['retail.attendance.punch'].search_count(
                board._punch_domain())
            board.exception_count = self.env['retail.attendance.day'].search_count(
                board._exception_domain())
            board.forgotten_count = self.env['retail.attendance.day'].search_count(
                board._forgotten_domain())

    @api.depends('date_from', 'date_to', 'department_scope_ids', 'employee_id')
    def _compute_exception_day_ids(self):
        # Deliberately NOT sudo. The docstring's own promise is that a board never shows a different
        # definition of "lateness" or "forgotten" than the plain list somebody already knows -- and
        # that list has always been filtered by each viewer's own branch rule, silently, through the
        # ordinary search. A sudo'd search here would find rows outside the viewer's allowed
        # branches and then hand their ids straight to the client, which reads them in the viewer's
        # own session and raises AccessError instead of the plain list's quiet narrowing. Bug fixed
        # a restricted viewer opening a company-wide board (no department_id) got a hard error
        # moving between months, not a filtered board.
        Punch = self.env['retail.attendance.punch']
        Day = self.env['retail.attendance.day']
        for board in self:
            if not board.date_from:
                board.exception_day_ids = board.forgotten_day_ids = board.punch_ids = False
                continue
            # The latest scans only: a month is thousands of them, and the Punches button opens
            # them all in their own list.
            board.punch_ids = Punch.search(board._punch_domain(), order='punch_time desc',
                                           limit=PUNCHES_SHOWN)
            board.exception_day_ids = Day.search(board._exception_domain())
            board.forgotten_day_ids = Day.search(board._forgotten_domain())

    # ------------------------------------------------------------------ what each button opens Each
    # domain starts from the same one the stock menu action already uses -- action_view_* below only
    # adds the cycle's own dates and, if set, its branch -- so a board never shows a different
    # definition of "lateness" or "forgotten" than the plain list somebody already knows.

    def _punch_domain(self):
        self.ensure_one()
        # Cairo's days, not UTC's: punch_time is stored in UTC, so cutting at UTC midnight put
        # the scans between 00:00 and 03:00 on the wall into the day -- and on the 21st the
        # month -- before.
        Daily = self.env['ar.daily.attendance']
        tz = Daily._local_timezone()
        start, _end = Daily._day_bounds_utc(self.date_from, tz)
        _start, end = Daily._day_bounds_utc(self.date_to, tz)
        domain = [('punch_time', '>=', start), ('punch_time', '<', end)]
        if self.employee_id:
            domain.append(('employee_id', '=', self.employee_id.id))
        elif self.department_id:
            domain.append(('department_id', 'in', self.department_scope_ids.ids))
        return domain

    def _exception_domain(self):
        self.ensure_one()
        return (LATE_DAY_DOMAIN
                + [('date', '>=', self.date_from), ('date', '<=', self.date_to)]
                + self._employee_domain())

    def _forgotten_domain(self):
        self.ensure_one()
        return ([('missing_punch', '=', True), ('is_closed', '=', False),
                 ('date', '>=', self.date_from), ('date', '<=', self.date_to)]
                + self._employee_domain())

    def action_view_punches(self):
        self.ensure_one()
        return self._retail_open('retail.attendance.punch', _("Punches"),
                                     self._punch_domain())

    def action_view_exceptions(self):
        self.ensure_one()
        return self._retail_open('retail.attendance.day', _("Lateness and Deductions"),
                                     self._exception_domain())

    def action_view_forgotten(self):
        self.ensure_one()
        return self._retail_open('retail.attendance.day', _("Forgotten Punches"),
                                     self._forgotten_domain())

    def _retail_open(self, model, name, domain):
        return {'type': 'ir.actions.act_window', 'name': name, 'res_model': model,
                'view_mode': 'list,form', 'domain': domain,
                'context': {'search_default_by_employee': 1}}

    # ------------------------------------------------------------------ moving between months

    def action_retail_previous_cycle(self):
        return self._retail_neighbour_cycle(-1)

    def action_retail_next_cycle(self):
        return self._retail_neighbour_cycle(1)

    def action_retail_current_cycle(self):
        self.ensure_one()
        return self._retail_open_month(self.env.company._retail_financial_month()[0])

    def _retail_neighbour_cycle(self, direction):
        self.ensure_one()
        return self._retail_open_month(self.date_from + relativedelta(months=direction))

    def _retail_open_month(self, anchor):
        """The board for the financial month holding `anchor`, keeping this board's branch and
        employee, made if it does not exist yet."""
        date_from, date_to = self.env.company._retail_financial_month(anchor)
        scope = {'department_id': self.department_id.id, 'employee_id': self.employee_id.id}
        return self._retail_board_action(
            [('date_from', '=', date_from)] + [(name, '=', value) for name, value in scope.items()],
            dict(scope, date_from=date_from, date_to=date_to))

    @api.model
    def _retail_open_current(self):
        """The menu's own action: today's board, for the whole company, made if it does not
        exist yet -- so opening the menu never shows an empty list."""
        date_from, date_to = self.env.company._retail_financial_month()
        return self._retail_board_action(
            [('date_from', '=', date_from), ('department_id', '=', False),
             ('employee_id', '=', False)],
            {'date_from': date_from, 'date_to': date_to})

    @api.model
    def _retail_board_action(self, domain, values):
        """Open the board matching `domain`, made from `values` if there is none yet.

        A board holds no figure of its own -- only the month and the filters, and everything on
        it is counted with the viewer's own access -- so whoever may read boards may have one
        made for them. Making it as the user refused the general manager, who reads boards and
        creates none, the first time a month was opened."""
        self.check_access('read')
        Board = self.sudo()
        board = Board.search(domain, limit=1) or Board.create(values)
        return {'type': 'ir.actions.act_window', 'res_model': self._name,
                'res_id': board.id, 'view_mode': 'form', 'target': 'current'}
