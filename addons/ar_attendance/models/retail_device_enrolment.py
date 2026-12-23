from odoo import _, api, fields, models
from odoo.addons.ar_hr.models.retail_employee_transfer import _retail_site
from odoo.exceptions import UserError, ValidationError




def fingerprint_label(env, order):
    """'First', 'Second' ... as people say it, for the order a number holds."""
    names = [env._("First"), env._("Second"), env._("Third"), env._("Fourth"), env._("Fifth")]
    if not order:
        return ''
    return names[order - 1] if order <= len(names) else env._("No. %(order)s", order=order)


class RetailDeviceEnrolment(models.Model):
    """Who a given number on a given terminal belongs to.

    This model exists because matching on hr.employee.barcode alone is wrong the moment there is
    more than one terminal. Every ZKTeco unit numbers its own staff from 1 upwards, independently
    of every other unit -- the punch model has always documented that, and there is a test
    asserting two devices may reuse the same number. But barcode is unique across the whole
    database, so "the employee whose barcode is 1" is a single person company-wide, and a punch
    from user 1 at Giza would have resolved to the person holding badge 1 at head office. Both
    branches' attendance would have landed on one employee, and the record rules would then have
    shown each manager somebody else's staff.

    So the identity of a punch is the pair, not the number:

        (device, device_user_id) -> employee

    Many-to-one in both directions that matter: two terminals may each have a user 1 who are
    different people, and one person may be enrolled on several terminals under different numbers,
    which is what happens when staff cover another branch.

    No date ranges, deliberately. A badge reassigned to a new hire is a change to this row, and
    the punches already matched keep the employee they were stamped with -- the same reasoning
    that made the punch's branch a stamped copy rather than a related field. History lives on the
    punches, which is where it can still be read; a versioned enrolment table would put it in two
    places and let them disagree.
    """
    _name = 'retail.device.enrolment'
    _description = "Terminal Enrolment"
    _order = 'device_id, device_user_id'
    _rec_name = 'device_user_id'

    device_id = fields.Many2one(
        'retail.biometric.device',
        string="Device",
        required=True,
        index=True,
        ondelete='cascade',
        help="The terminal this number was read from. Half of the identity: the same number on "
             "another terminal is a different person.",
    )
    device_user_id = fields.Char(
        string="Number on Device",
        required=True,
        index=True,
        help="The employee's number on this terminal, exactly as it reports it. Text rather than "
             "a number, because '007' and '7' are different enrolments.",
    )
    employee_id = fields.Many2one(
        'hr.employee',
        string="Employee",
        required=True,
        index=True,
        ondelete='cascade',
        help="Who that number belongs to on this terminal.",
    )
    department_id = fields.Many2one(
        related='device_id.department_id', string="Branch", store=True, readonly=True,
    )
    active = fields.Boolean(
        default=True,
        help="Archive an enrolment that no longer applies. Punches already matched keep the "
             "employee they were stamped with.",
    )
    note = fields.Text()
    # Somebody who covers another branch is registered on that branch's terminal too, under that
    # terminal's own number. Each of a person's numbers says which of their fingerprints it is --
    # the first is where they work, the next ones where they cover -- so the employee's file reads
    # as "first at Maryoutia, second at Giza" rather than as two rows nobody can tell apart. Given
    # by the system, never chosen (owner: "automatically").
    fingerprint_order = fields.Integer(
        string="Fingerprint No.", index=True, copy=False, readonly=True,
        help="Which of the employee's fingerprints this number is, given by itself: the first "
             "where they work, the next ones on the terminals of branches they cover.")
    fingerprint_label = fields.Char(string="Fingerprint", compute='_compute_fingerprint_label')
    last_punch_at = fields.Datetime(
        string="Last Punch", compute='_compute_last_punch_at',
        help="The last time this number scanned on this terminal.")

    # One number on one terminal is one person. Not unique on device_user_id alone: that is the
    # whole bug this model was written to fix.
    _enrolment_uniq = models.Constraint(
        'unique (device_id, device_user_id)',
        "This number is already enrolled to somebody on this terminal.",
    )

    @api.model
    def default_get(self, fields_list):
        """Adding a code from the employee's own screen should mean typing the number, and that
        is all.

        The terminal cannot be dropped from the pairing -- the same number is a different person at
        every branch, which is the defect this model exists to prevent -- but it is not something
        anybody should have to look up. An employee at a site with one door has exactly one
        terminal the number could belong to, so that one is filled in.

        Filled in ONLY when the answer is unambiguous: a site with two terminals still asks, rather
        than picking whichever came first and being quietly wrong at the branches that grow.

        The walk up the department tree is not decoration either. Employees sit in a section
        (الكاشير, التشغيل) and the terminal is registered on the branch above it, so asking the
        employee's own department directly finds nothing for every real member of staff.
        """
        values = super().default_get(fields_list)
        if 'device_id' not in fields_list or values.get('device_id'):
            return values
        employee = self.env['hr.employee'].browse(
            self.env.context.get('default_employee_id') or []).exists()
        department = employee.department_id
        branch_ids = []
        while department:
            branch_ids.append(department.id)
            department = department.parent_id
        if not branch_ids:
            return values
        devices = self.env['retail.biometric.device'].sudo().search(
            [('department_id', 'in', branch_ids)])
        if len(devices) == 1:
            values['device_id'] = devices.id
        return values

    @api.depends('fingerprint_order')
    def _compute_fingerprint_label(self):
        for enrolment in self:
            enrolment.fingerprint_label = fingerprint_label(self.env, enrolment.fingerprint_order)

    def _compute_last_punch_at(self):
        Punch = self.env['retail.attendance.punch'].sudo()
        last = {}
        if self.ids:
            for device, number, moment in Punch._read_group(
                    [('device_id', 'in', self.device_id.ids),
                     ('device_user_id', 'in', list(set(self.mapped('device_user_id'))))],
                    ['device_id', 'device_user_id'], ['punch_time:max']):
                last[(device.id, number)] = moment
        for enrolment in self:
            enrolment.last_punch_at = last.get(
                (enrolment.device_id.id, enrolment.device_user_id), False)

    @api.model
    def _retail_next_fingerprint(self, employee, exclude=None):
        """The lowest order none of the employee's active numbers holds."""
        taken = set(self.sudo().search([
            ('employee_id', '=', employee.id), ('id', 'not in', (exclude or self).ids),
        ]).mapped('fingerprint_order'))
        order = 1
        while order in taken:
            order += 1
        return order

    @api.constrains('employee_id', 'fingerprint_order', 'active')
    def _check_fingerprint_order_once(self):
        for enrolment in self.filtered(lambda e: e.active and e.fingerprint_order):
            twin = self.sudo().search([
                ('id', '!=', enrolment.id), ('employee_id', '=', enrolment.employee_id.id),
                ('fingerprint_order', '=', enrolment.fingerprint_order)], limit=1)
            if twin:
                raise ValidationError(_(
                    "%(name)s already has a %(order)s fingerprint: number %(number)s on "
                    "%(device)s.",
                    name=enrolment.employee_id.name,
                    order=enrolment.fingerprint_label,
                    number=twin.device_user_id, device=twin.device_id.display_name))

    @api.model
    def _retail_backfill_fingerprint_order(self):
        """Numbers enrolled before the order existed: by the order they were recorded in, per
        employee. Only the empty ones, so an order HR corrected is never moved again."""
        empty = self.sudo().search(
            ['|', ('fingerprint_order', '=', False), ('fingerprint_order', '=', 0)],
            order='employee_id, id')
        for enrolment in empty:
            enrolment.fingerprint_order = self._retail_next_fingerprint(
                enrolment.employee_id, exclude=enrolment)

    @api.constrains('device_user_id')
    def _check_device_user_id_not_blank(self):
        for enrolment in self:
            if not (enrolment.device_user_id or '').strip():
                raise ValidationError(_("The number on the device cannot be blank."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('device_user_id'):
                vals['device_user_id'] = vals['device_user_id'].strip()
        enrolments = super().create(vals_list)
        for enrolment in enrolments.filtered(lambda e: e.active and not e.fingerprint_order):
            enrolment.fingerprint_order = self._retail_next_fingerprint(
                enrolment.employee_id, exclude=enrolment)
        enrolments._rematch_punches()
        return enrolments

    def write(self, vals):
        if vals.get('device_user_id'):
            vals['device_user_id'] = vals['device_user_id'].strip()
        # A number passing to somebody else, or given back, is no longer its old owner's first or
        # second: the order is worked out again for whoever holds it now. Brought back from the
        # archive, it is worked out again too: it came back as order 0 and the tab read "
        # fingerprint".
        if ('employee_id' in vals or 'active' in vals) \
                and 'fingerprint_order' not in vals:
            vals = dict(vals, fingerprint_order=False)
        result = super().write(vals)
        if 'fingerprint_order' in vals and not vals['fingerprint_order']:
            for enrolment in self.filtered('active'):
                enrolment.fingerprint_order = self._retail_next_fingerprint(
                    enrolment.employee_id, exclude=enrolment)
        if {'device_id', 'device_user_id', 'employee_id', 'active'} & set(vals):
            self._rematch_punches()
        return result

    def _rematch_punches(self):
        """Attach whatever was already waiting under these numbers.

        Runs from create and write so that every route into this table -- the linking wizard, a
        spreadsheet import, the terminal roster import, somebody typing a row by hand -- empties
        the unknown list without having to remember to. That is what makes that list trustworthy
        as a to-do rather than something HR has to refresh.
        """
        waiting = self.env['retail.attendance.punch'].sudo()
        # A number given to somebody is nobody's "not an employee" any more: the mark stayed and
        # silently set aside the scans of whoever held the number next.
        Ignored = self.env['retail.ignored.number'].sudo()
        for enrolment in self.filtered('active'):
            Ignored.search([('device_id', '=', enrolment.device_id.id),
                            ('device_user_id', '=', enrolment.device_user_id)]).unlink()
            waiting |= waiting.search([
                ('state', 'in', ('unmatched', 'ignored')),
                ('device_id', '=', enrolment.device_id.id),
                ('device_user_id', '=', enrolment.device_user_id),
            ])
        waiting.action_resolve_employee()
        return waiting

    @api.model
    def _retail_enrol(self, device, code, employee, order=None):
        """Record that `code` on `device` is `employee`, from the link screen or the transfer
        screen alike, and return the enrolment."""
        code = (code or '').strip()
        existing = self.with_context(active_test=False).search([
            ('device_id', '=', device.id), ('device_user_id', '=', code)], limit=1)
        if existing.active and existing.employee_id == employee:
            return existing
        if existing.active:
            # The unique index would refuse this anyway, but as a raw database error naming
            # neither the terminal, the number, nor the person already holding it.
            raise UserError(_(
                "Number %(code)s on %(device)s is already enrolled to %(name)s. Reassign it on "
                "the enrolment record itself if that is wrong.",
                code=code, device=device.display_name, name=existing.employee_id.display_name))
        values = {'employee_id': employee.id}
        if order:
            values['fingerprint_order'] = order
        if existing:
            # An archived row is a number somebody gave back -- a leaver's -- so it is free, and
            # taking the row over is how it passes to the next person (the pair stays unique
            # across archived rows too).
            existing.write(dict(values, active=True))
            return existing
        return self.create(dict(values, device_id=device.id, device_user_id=code))

    @api.model
    def _employee_for(self, device_id, device_user_id):
        """The employee enrolled under this number on this device, or an empty recordset."""
        enrolment = self.sudo().search([
            ('device_id', '=', device_id),
            ('device_user_id', '=', (device_user_id or '').strip()),
        ], limit=1)
        return enrolment.employee_id


class HrEmployeeTerminalsThatMatter(models.Model):
    _inherit = 'hr.employee'

    @api.model
    def _retail_terminals_that_matter(self, employees, day, enrolled, scanned=None):
        """{employee id: (terminal ids, every)}: the terminals whose silence holds the day of
        `employees` on `day`, and whether EVERY one of them must have delivered (else any one).

        Somebody may be enrolled on every branch's terminal. Their scans are on their own branch's terminal, so
        another branch's terminal speaking says nothing of them: what matters is every terminal of
        their branch on that day they are enrolled on, and any terminal that holds a scan of theirs
        in the window. Somebody enrolled on no terminal of their own branch keeps the old rule: any
        terminal of theirs that delivered will do.

        `enrolled` is {employee id: active terminal ids they are enrolled on}, `scanned` is
        {employee id: terminal ids with a scan of theirs in the window}; both read by the caller
        for the whole set, so this reads only the terminals' and departments' branches, once."""
        scanned = scanned or {}
        devices = self.env['retail.biometric.device'].sudo().browse(
            set().union(*enrolled.values()) if enrolled else ())
        sites = {}

        def site(department):
            if department.id not in sites:
                sites[department.id] = _retail_site(department) if department else department
            return sites[department.id]

        site_of = {device.id: site(device.department_id) for device in devices}
        result = {}
        for employee in employees.sudo():
            home = site(employee._retail_department_on(day))
            mine = set(enrolled.get(employee.id, ()))
            at_home = {device for device in mine if home and site_of.get(device) == home}
            result[employee.id] = (at_home | set(scanned.get(employee.id, ())), True) \
                if at_home else (mine, False)
        return result
