import logging
from datetime import date

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .day_memo import day_memo

_logger = logging.getLogger(__name__)

# Company-wide fallbacks. A branch that leaves a field empty gets these; a branch that fills one
# in overrides them for itself alone. Nothing here is a hard-coded rule -- these are only the
# values a newly created branch starts with.
DEFAULT_GRACE_MINUTES = 15
DEFAULT_PERMISSION_BALANCE_MINUTES = 240
DEFAULT_PERMISSION_CHARGE_MINUTES = 60
# From the financial month that began on 21 September 2026 a lateness takes its own minutes out of
# the balance (17 minutes late, 17 minutes charged) instead of a whole hour. The day before stays on
# the hour it was judged by: those months were paid on it.
DEFAULT_PERMISSION_MINUTES_FROM = date(2026, 9, 21)
# The first scan in and the last scan out from the financial month open now, which began on 21
# November 2026, so a day spent at two branches is not charged as short.
DEFAULT_FIRST_LAST_SCAN_FROM = date(2026, 11, 21)
# Changes #21 and #22 (no half day on the lateness or forgotten-punch ladder) start the same day.
DEFAULT_QUARTER_DAY_ONLY_FROM = DEFAULT_FIRST_LAST_SCAN_FROM


class RetailBranchPolicy(models.Model):
    """Everything that differs between one branch and another, in one record per branch.

    THE POINT OF THIS MODEL
    -----------------------
    Before it, the attendance rules lived in two places that could not be separated per branch:
    Python constants, and six ir.config_parameter keys that hold exactly one value for the whole
    company. Adding a branch therefore meant editing code, and giving one branch a different grace
    period was impossible without giving it to every other branch too.

    Here, a branch is a row. Opening a new one is data entry: create the policy, point it at the
    department, attach the terminal, set the shift source. No Python is touched, and no value in
    this file assumes how many branches exist or what any of them is called.

    Sub-departments inherit: a cashier desk inside a branch has no policy of its own and resolves
    upward to the branch's, so splitting a branch into sections later needs no new records.
    """
    _name = 'retail.branch.policy'
    _description = 'Branch Attendance Policy'
    _order = 'department_id'

    name = fields.Char(compute='_compute_name', store=True)
    department_id = fields.Many2one(
        'hr.department', required=True, ondelete='cascade', index=True,
        help="The branch, or the Administration department. Sub-departments below it inherit this "
             "policy unless they are given one of their own.",
    )
    active = fields.Boolean(default=True)

    # ------------------------------------------------------------------ where shifts come from
    shift_policy = fields.Selection(
        [('fixed', 'One fixed shift for everyone'),
         ('roster', 'Weekly roster entered by HR')],
        required=True, default='roster',
        help="Administration works one shift that never changes, so it is fixed. Branch hours are "
             "agreed weekly with the branch manager, so they are roster and HR enters them.",
    )
    fixed_shift_type_id = fields.Many2one(
        'retail.shift.type',
        help="Used only when the shift policy is fixed. Everyone in this department is expected on "
             "this shift every working day.")
    # Change 2:. HR sets the shifts a branch's people may work once; the scan then picks among them.
    # The planned shift stays the default: these only widen what a scan may match. An employee's own
    # list, when set, replaces the branch's.
    allowed_shift_type_ids = fields.Many2many(
        'retail.shift.type', 'retail_policy_allowed_shift_rel', 'policy_id', 'shift_id',
        string="Allowed Shifts",
        help="Shifts the branch's employees may work besides the planned one. Each check-in is "
             "matched to the nearest of them, so working another allowed shift is never late.")
    rest_dayofweek = fields.Selection(
        [('0', 'Monday'), ('1', 'Tuesday'), ('2', 'Wednesday'), ('3', 'Thursday'),
         ('4', 'Friday'), ('5', 'Saturday'), ('6', 'Sunday')],
        default='4',
        help="The weekly day off for a fixed-shift department. Friday for Retail Chain. Roster "
             "departments mark rest days in the roster itself instead.",
    )

    # ------------------------------------------------------------------ lateness and permissions
    grace_minutes = fields.Integer(
        default=DEFAULT_GRACE_MINUTES,
        help="Being this many minutes late, or fewer, costs nothing at all. One minute more and "
             "the lateness is charged against the permission balance.")
    permission_balance_minutes = fields.Integer(
        default=DEFAULT_PERMISSION_BALANCE_MINUTES,
        string="Monthly Permission Balance (minutes)",
        help="How many minutes of permission an employee has each month. Every lateness or early "
             "leaving past the grace period spends part of it, automatically. Once it cannot "
             "cover the next one, that one becomes a violation.")
    permission_charge_minutes = fields.Integer(
        default=DEFAULT_PERMISSION_CHARGE_MINUTES,
        string="Charged Per Occurrence (minutes)",
        help="What one lateness or early leaving took out of the balance, however long it was, "
             "on the days before 'Charged in Actual Minutes From'. A permission requested in "
             "advance and approved was charged the same amount.")
    permission_minutes_from = fields.Date(
        default=DEFAULT_PERMISSION_MINUTES_FROM,
        string="Charged in Actual Minutes From",
        help="From this day a lateness or early leaving takes its own minutes out of the balance: "
             "17 minutes late, 17 minutes charged. When the balance has less left than that, it "
             "gives what it has and only the rest is a violation. Days before it were charged "
             "the fixed amount per occurrence. Empty: the fixed amount, always.")
    permission_two_in_one_day = fields.Boolean(
        default=False,
        help="Off: an employee cannot spend a permission on arriving late and another on leaving "
             "early on the same day.")

    # ------------------------------------------------------------------ still to be confirmed
    # Two values HR may still change. They are fields rather than constants precisely because the
    # answer is expected to move, and changing it must not require a developer. (A third, whether
    # a permission has to be requested in advance, was settled by the regulation: it does not,
    # so the flag is gone and a request is only an alternative way of using the balance.)
    deduction_mode = fields.Selection(
        [('threshold', 'Fixed steps (warning, quarter day, half day)'),
         ('per_minute', 'Proportional to the minutes lost')],
        required=True, default='threshold',
        help="How a violation becomes a deduction once the permission balance is spent. Currently "
             "steps; HR may switch to charging the actual minutes above the grace period.")
    warning_reset = fields.Selection(
        [('monthly', 'Every month'), ('yearly', 'Every year'), ('never', 'Never')],
        required=True, default='monthly',
        help="When the count of previous violations goes back to zero, which decides whether the "
             "next one is a warning or a deduction.")
    quarter_day_only_from = fields.Date(
        default=DEFAULT_QUARTER_DAY_ONLY_FROM,
        string="Quarter Day Only From",
        help="From this day the ladders stop at a quarter day: a lateness the permission balance "
             "cannot cover, and a forgotten punch, are a warning the first time in the month and "
             "a quarter of a day every time after, however long the lateness and however many "
             "the forgotten punches. Days before it keep the old ladder, half a day included. "
             "Empty: the old ladder.")
    first_last_scan_from = fields.Date(
        default=DEFAULT_FIRST_LAST_SCAN_FROM,
        string="First and Last Scan From",
        help="From this day the first scan of a shift day is the check-in and the last is the "
             "check-out, whatever was scanned between them. A day with one scan only is a "
             "forgotten punch. Days before it were paired two scans at a time. Empty: two scans "
             "at a time.")

    # ------------------------------------------------------------------ overtime HR's overtime
    # rules are uniform across the company -- one rate, no premium for a rest day or a night shift,
    # no ceiling. They still live here rather than in Python for the reason every other value does:
    # the unit that can differ is the branch, and the one thing that already differs is whether a
    # department is entitled at all. Head office is not, every branch is, and that distinction is
    # exactly a per-department fact.

    overtime_eligible = fields.Boolean(
        default=True, string="Entitled To Overtime",
        help="Off for head office: Administration staff are salaried for the month rather than "
             "for the hours, so no overtime is calculated for them at all. On for every branch.")
    overtime_increment_minutes = fields.Integer(
        default=60, string="Counted In Blocks Of (minutes)",
        help="Overtime is only counted in whole blocks of this size, rounded down. At 60, working "
             "50 minutes past the shift end pays nothing and 1 hour 50 pays one hour.")
    overtime_days_per_month = fields.Integer(
        default=30, string="Days Per Month",
        help="The divisor that turns a monthly basic salary into a daily one, before it is "
             "divided again by the paid hours per day to give an hourly rate.")
    overtime_needs_manager_approval = fields.Boolean(
        default=True, string="Overtime Must Be Approved",
        help="On: calculated overtime waits until the General Manager approves or refuses it. "
             "Off: it is approved as soon as it is calculated.")

    # ------------------------------------------------------------------ pairing, per branch
    # Empty means use the company default. Zero would be a real value and a dangerous one, so these
    # are nullable integers read through a helper rather than plain defaults.
    duplicate_window_seconds = fields.Integer(
        help="Two scans closer together than this are one event, not a check-in and a check-out. "
             "Leave empty to use the company setting.")
    open_punch_grace_hours = fields.Integer(
        help="How long a scan waits for its partner before it is reported as a missing check-out. "
             "Leave empty to use the company setting.")
    shift_length_warning_hours = fields.Integer(
        help="A paired shift longer than this is flagged for a glance. It is never refused. "
             "Leave empty to use the company setting.")
    late_leave_margin_hours = fields.Integer(
        help="How long after the shift ends a scan is still that shift's check-out. Covers "
             "overtime and a slow closing. Leave empty to use the company setting.")
    early_arrival_margin_hours = fields.Integer(
        help="How long before the shift starts a scan already counts as that shift's check-in. "
             "Leave empty to use the company setting.")

    # Computed rather than a One2many: the device points at hr.department, not at this model, and
    # inventing a second link would let the two disagree about which branch a terminal belongs to.
    device_ids = fields.Many2many(
        'retail.biometric.device', string='Terminals', compute='_compute_device_ids',
        help="The terminals installed at this branch. Shown here so one screen answers what this "
             "branch is and what hardware reports it.")
    device_count = fields.Integer(compute='_compute_device_ids')
    employee_count = fields.Integer(compute='_compute_employee_count')

    _department_unique = models.Constraint(
        'unique (department_id)',
        "This department already has an attendance policy.",
    )

    @api.depends('department_id')
    def _compute_name(self):
        for policy in self:
            policy.name = policy.department_id.name or _('Unnamed branch')

    def _compute_device_ids(self):
        Device = self.env['retail.biometric.device']
        for policy in self:
            devices = Device.search(
                [('department_id', 'child_of', policy.department_id.id)]
            ) if policy.department_id else Device.browse()
            policy.device_ids = devices
            policy.device_count = len(devices)

    def _compute_employee_count(self):
        for policy in self:
            policy.employee_count = self.env['hr.employee'].search_count(
                [('department_id', 'child_of', policy.department_id.id)]
            ) if policy.department_id else 0

    @api.constrains('shift_policy', 'fixed_shift_type_id')
    def _check_fixed_shift(self):
        for policy in self:
            if policy.shift_policy == 'fixed' and not policy.fixed_shift_type_id:
                raise ValidationError(_(
                    "%(branch)s is set to one fixed shift, so it needs to say which shift.",
                    branch=policy.name))

    @api.constrains('grace_minutes', 'permission_balance_minutes', 'permission_charge_minutes')
    def _check_positive(self):
        for policy in self:
            if policy.grace_minutes < 0 or policy.permission_balance_minutes < 0 \
                    or policy.permission_charge_minutes < 0:
                raise ValidationError(_(
                    "Grace, permission balance and the amount charged per occurrence cannot be "
                    "negative."))

    def _retail_charges_actual_minutes(self, day):
        """Whether `day` spends the balance by the minute rather than a fixed amount per
        occurrence."""
        self.ensure_one()
        return bool(self.permission_minutes_from) and day >= self.permission_minutes_from

    def _retail_quarter_day_only(self, day):
        """Whether `day` falls under the regulation with no half day on either ladder."""
        self.ensure_one()
        return bool(self.quarter_day_only_from) and day >= self.quarter_day_only_from

    def _retail_first_and_last_scan(self, day):
        """Whether `day` is read as its first scan in and its last scan out."""
        self.ensure_one()
        return bool(self.first_last_scan_from) and day >= self.first_last_scan_from

    @api.constrains('overtime_increment_minutes', 'overtime_days_per_month')
    def _check_overtime_numbers(self):
        # Both are divisors or block sizes. Zero would either divide by zero when deriving the
        # hourly rate or make every minute a payable block, and either would reach a payslip.
        for policy in self:
            if policy.overtime_increment_minutes <= 0:
                raise ValidationError(_(
                    "Overtime has to be counted in blocks of at least one minute. To stop paying "
                    "overtime at this branch, untick 'Entitled To Overtime' instead."))
            if policy.overtime_days_per_month <= 0:
                raise ValidationError(_(
                    "Days per month divides the salary, so it cannot be zero or negative."))

    # ------------------------------------------------------------------ resolution

    @api.model
    def _for_department(self, department):
        """The policy governing `department`, inherited from above if it has none of its own.

        Walks up parent_id rather than searching downward with child_of, because the question being
        asked is which branch this desk belongs to, and the answer is the nearest ancestor that has
        an opinion.
        """
        memo = day_memo(self.env)
        key = ('policy', department.id, self.env.su)
        if memo is not None and key in memo:
            return memo[key]
        policy = self._retail_for_department(department)
        if memo is not None:
            memo[key] = policy
        return policy

    def _retail_for_department(self, department):
        node = department
        seen = set()
        while node and node.id not in seen:
            seen.add(node.id)
            policy = self.search([('department_id', '=', node.id)], limit=1)
            if policy:
                return policy
            node = node.parent_id
        return self.browse()

    @api.model
    def _retail_policies_by_department(self, departments):
        """{department id: policy} for every department in `departments`, in two queries total.

        _for_department answers the same question one department at a time, and searches once per
        ancestor while it walks up -- so the dashboard, which asks it for every active employee,
        was spending depth-of-tree queries per person. At 136 employees that is the single biggest
        cost of loading the board, and it grows with every employee and every new branch.

        Here the whole policy table and the whole department tree are read once, and the walk up
        happens in memory. Same answer, same inheritance rule -- the nearest ancestor with an
        opinion wins -- and the result is memoised per ancestor so a branch of 40 people resolves
        its chain once.
        """
        departments = departments.sudo()
        if not departments:
            return {}
        # The resolution rule must stay identical to _for_department: the nearest ancestor with
        # an opinion wins, a loop in the tree terminates, and no policy anywhere means an empty
        # recordset rather than a guess.

        by_department = {
            policy.department_id.id: policy
            for policy in self.sudo().search([('department_id', '!=', False)])}
        # Walking up still reads parent_id, but each ancestor is read at most once and
        # ancestors are shared -- so the cost is the depth of the tree, not the number of
        # employees, which is the whole point.
        parent_of = {}

        def parent(department):
            if department.id not in parent_of:
                parent_of[department.id] = department.parent_id
            return parent_of[department.id]

        resolved = {}

        def resolve(department):
            chain, node, seen = [], department, set()
            while node and node.id not in seen:
                seen.add(node.id)
                if node.id in resolved:
                    break
                if node.id in by_department:
                    resolved[node.id] = by_department[node.id]
                    break
                chain.append(node)
                node = parent(node)
            answer = resolved.get(node.id, self.browse()) if node else self.browse()
            for link in chain:
                resolved[link.id] = answer
            return resolved.get(department.id, answer)

        return {department.id: resolve(department) for department in departments}

    def action_view_employees(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Employees'),
            'res_model': 'hr.employee',
            'view_mode': 'list,form',
            'domain': [('department_id', 'child_of', self.department_id.id)],
        }

    # ------------------------------------------------------------------ seeding

    @api.model
    def _seed_default_policies(self):
        """Give every department that needs one a policy, without overwriting any that exist.

        Called from a <function> outside noupdate, following the pattern the branch seed data
        already uses: a record inside noupdate is written once and never revisited, so an already
        installed database would never receive it.

        Guarded twice over. It creates only what is missing, and it decides the shift policy from
        the department's own position in the tree rather than from any list of names -- so the two
        branches that have not opened yet, and every branch opened after them, are covered by the
        same three lines. Nothing here counts branches or knows what they are called.
        """
        Department = self.env['hr.department']
        admin_shift = self.env.ref('ar_attendance.shift_admin_9_5',
                                   raise_if_not_found=False)
        created = 0

        branches = Department.search([]).filtered(lambda d: d._retail_is_branch())
        with_terminals = self.env['retail.biometric.device'].sudo().search(
            []).mapped('department_id')

        for department in branches | with_terminals:
            if self.search_count([('department_id', '=', department.id)]):
                continue
            is_branch = department in branches
            values = {
                'department_id': department.id,
                # A branch is rostered weekly with its manager; anything else that reports through
                # a terminal is head office, which works one shift that never changes.
                'shift_policy': 'roster' if is_branch else 'fixed',
                'rest_dayofweek': '4',
                # Head office is salaried for the month. Derived from the department's position in
                # the tree rather than from its name, so the two branches that have not opened yet
                # -- and every branch opened after them -- are covered by the same line.
                'overtime_eligible': is_branch,
            }
            if not is_branch and admin_shift:
                values['fixed_shift_type_id'] = admin_shift.id
            elif not is_branch:
                # No shift to point at, and a fixed policy without one is refused by the
                # constraint. Roster is the honest fallback: it says nothing rather than
                # inventing hours.
                values['shift_policy'] = 'roster'
            self.create(values)
            created += 1

        if created:
            _logger.info("retail: seeded %s branch attendance policies", created)
        return created

    @api.model
    def _seed_overtime_defaults(self):
        """Set overtime entitlement on policies that predate the field. Runs exactly once.

        The field arrives with a Python default of True, which is right for a branch and wrong for
        head office, so every policy that already existed when it was added needs correcting once.
        After that it is HR's value, and an upgrade must not touch it again -- somebody may
        deliberately have suspended overtime at one branch, and a helpful re-run would quietly
        switch it back on.

        Hence the marker parameter rather than a value-based guard. There is no "still the seeded
        value" to test for on a boolean: False could equally be the default this function wrote or
        a decision HR made afterwards, and those must not be confused. A run-once marker is the
        only honest way to tell them apart.
        """
        marker = 'ar_attendance.overtime_defaults_seeded'
        parameters = self.env['ir.config_parameter'].sudo()
        if parameters.get_param(marker):
            return 0

        corrected = 0
        for policy in self.search([]):
            if policy.department_id._retail_is_branch():
                continue
            if policy.overtime_eligible:
                policy.overtime_eligible = False
                corrected += 1

        parameters.set_param(marker, fields.Date.context_today(self).isoformat())
        if corrected:
            _logger.info(
                "retail: %s non-branch departments set as not entitled to overtime", corrected)
        return corrected
