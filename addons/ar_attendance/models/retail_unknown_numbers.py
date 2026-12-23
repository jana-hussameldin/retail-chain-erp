"""Unknown numbers on one screen, a line each.

The punches screen listed an unknown number once per scan: nine scans of number 47 were nine rows
of the same question. Now
  * the "Unknown" button on the punches screen carries how many numbers wait, and a yellow strip
    says so above it -- only while there are any;
  * pressing it opens one row per number and terminal: how many scans, from when to when, and who
    it probably is, with "Link" and "Not an employee" beside it.
No menu of its own: it is reached from the screen people already open.

"Not an employee" (a test scan, the technician) puts the number on a list; its scans leave every
unknown count and come back by themselves the moment somebody is enrolled under the number.
"""
from odoo import _, api, fields, models, tools
from odoo.exceptions import UserError


class RetailIgnoredNumber(models.Model):
    _name = 'retail.ignored.number'
    _description = "Terminal number that is not an employee"
    _rec_name = 'device_user_id'

    device_id = fields.Many2one('retail.biometric.device', required=True, index=True,
                                ondelete='cascade')
    device_user_id = fields.Char(string="Number on Device", required=True, index=True)
    user_id = fields.Many2one('res.users', string="Marked by", default=lambda self: self.env.user,
                              readonly=True)

    _ignored_uniq = models.Constraint('unique (device_id, device_user_id)',
                                      "This number is already marked as not an employee.")

    @api.model
    def _retail_pairs(self, device_ids, codes):
        """{(device id, number)} marked as not an employee, among those asked about."""
        if not device_ids or not codes:
            return set()
        return {(row.device_id.id, row.device_user_id) for row in self.sudo().search([
            ('device_id', 'in', list(device_ids)), ('device_user_id', 'in', list(codes))])}


# How far ahead of the next name a suggestion has to be to be shown on the list.
CLEAR_LEAD = 1.0


class RetailUnknownNumber(models.Model):
    _name = 'retail.unknown.number'
    _description = "Unknown terminal number"
    _auto = False
    _order = 'punch_count desc, last_seen desc'
    # Read from the tables: these tell the ORM to write pending scans first.
    _depends = {
        'retail.attendance.punch': ['device_id', 'device_user_id', 'state', 'punch_time',
                                        'active', 'department_id'],
        'retail.biometric.device': ['department_id'],
    }
    _rec_name = 'device_user_id'

    device_id = fields.Many2one('retail.biometric.device', string="Terminal", readonly=True)
    department_id = fields.Many2one('hr.department', string="Branch", readonly=True)
    device_user_id = fields.Char(string="Number", readonly=True)
    punch_count = fields.Integer(string="Scans", readonly=True)
    first_seen = fields.Datetime(string="From", readonly=True)
    last_seen = fields.Datetime(string="To", readonly=True)
    ignored = fields.Boolean(string="Not an Employee", readonly=True)
    suggestion = fields.Char(string="Probably", compute='_compute_suggestion')
    suggestion_reason = fields.Char(compute='_compute_suggestion')

    # Archived scans stay out (house rule: the 10,492 archived are never counted again), and
    # the link and ignore buttons act through the ORM, which cannot see them either: counted
    # here they made numbers nobody could link. The branch is where the number was last
    # scanned, which survives the terminal moving.
    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE VIEW %s AS
            SELECT min(p.id) AS id, p.device_id,
                   coalesce((array_agg(p.department_id ORDER BY p.punch_time DESC)
                             FILTER (WHERE p.department_id IS NOT NULL))[1],
                            min(d.department_id)) AS department_id,
                   btrim(p.device_user_id) AS device_user_id,
                   count(*) AS punch_count,
                   min(p.punch_time) AS first_seen, max(p.punch_time) AS last_seen,
                   bool_and(p.state = 'ignored') AS ignored
              FROM retail_attendance_punch p
              JOIN retail_biometric_device d ON d.id = p.device_id
             WHERE p.state IN ('unmatched', 'ignored') AND p.device_user_id IS NOT NULL
               AND p.active
          GROUP BY p.device_id, btrim(p.device_user_id)
        """ % self._table)  # nosec B608 # the model's own _table, never input

    def _compute_suggestion(self):
        Punch = self.env['retail.attendance.punch']
        memo = {}
        for row in self:
            found = [] if row.ignored else Punch._retail_suggest_owners(
                row.device_id, row.device_user_id, memo)
            # A name only when it clearly beats the next one. On a tie the alphabet chose, and every
            # number on a terminal read the same person.
            if len(found) > 1 and found[0][1] - found[1][1] < CLEAR_LEAD:
                found = []
            row.suggestion = found[0][0].name if found else False
            row.suggestion_reason = "; ".join(found[0][2]) if found else False

    def _retail_punches(self):
        self.ensure_one()
        return self.env['retail.attendance.punch'].search([
            ('device_id', '=', self.device_id.id), ('device_user_id', '=', self.device_user_id),
            ('state', 'in', ('unmatched', 'ignored'))])

    def action_link(self):
        """The link screen, for every scan of this number."""
        self.ensure_one()
        return self._retail_punches().action_open_link_wizard()

    def action_ignore(self):
        self._check_hr()
        Ignored = self.env['retail.ignored.number'].sudo()
        for row in self:
            if not Ignored.search_count([('device_id', '=', row.device_id.id),
                                         ('device_user_id', '=', row.device_user_id)]):
                Ignored.create({'device_id': row.device_id.id,
                                'device_user_id': row.device_user_id})
            row._retail_punches().sudo().write({'state': 'ignored'})
        self.invalidate_model()
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def action_unignore(self):
        self._check_hr()
        for row in self:
            self.env['retail.ignored.number'].sudo().search([
                ('device_id', '=', row.device_id.id),
                ('device_user_id', '=', row.device_user_id)]).unlink()
            punches = row._retail_punches().sudo()
            punches.write({'state': 'unmatched'})
            punches.action_resolve_employee()
        self.invalidate_model()
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def _check_hr(self):
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("Only HR marks a number as not an employee."))


class RetailPunchUnknownNotice(models.Model):
    _inherit = 'retail.attendance.punch'

    @api.model
    def retail_quick_notice(self):
        """The strip and the count above the punches screen (see ar_theme's quick bar)."""
        Number = self.env['retail.unknown.number']
        if not Number.has_access('read'):
            return {}
        rows = Number.search([('ignored', '=', False)])
        if not rows:
            return {}
        return {
            'text': _("%(numbers)s numbers on the terminals belong to nobody: %(scans)s scans "
                      "counted for no one", numbers=len(rows),
                      scans=sum(rows.mapped('punch_count'))),
            'button': _("Show them"),
            'action': 'ar_attendance.action_unknown_numbers',
            'badges': {'unknown': len(rows)},
        }
