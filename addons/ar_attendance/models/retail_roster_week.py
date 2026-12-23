"""A branch's week of roster as a whole: its draft, and who approved it.

. The roster itself stays one row per person per day (retail.shift.roster), and
nothing is written there before the week is approved. Until then the week is a
draft kept here, so it can be left and taken up again, and it is the one draft of that week: one
row per branch and week.

`plan` is the draft: {employee id: seven days from Saturday, each [shift id or false, day off,
supervises]}. On an approved week it holds whatever HR or operations are changing and have not yet
approved again. `acknowledged` are the exceptions somebody looked at and let stand.
"""
from odoo import api, fields, models


class RetailRosterWeek(models.Model):
    _name = 'retail.roster.week'
    _description = "Branch Roster Week"
    _order = 'week_start desc, department_id'

    department_id = fields.Many2one('hr.department', string="Branch", required=True, index=True,
                                    ondelete='cascade')
    week_start = fields.Date(string="Week of", required=True, index=True,
                             help="The Saturday the week starts on.")
    state = fields.Selection([('draft', "Draft"), ('approved', "Approved")], required=True,
                             default='draft', index=True)
    plan = fields.Json(string="Draft", copy=False)
    acknowledged = fields.Json(string="Looked at", copy=False)
    drafted_by_id = fields.Many2one('res.users', string="Draft by", readonly=True,
                                    ondelete='set null')
    drafted_on = fields.Datetime(string="Draft saved on", readonly=True)
    approved_by_id = fields.Many2one(
        'res.users', string="Approved by", readonly=True, ondelete='set null',
        help="Empty on a week the branch's weekly repeat wrote by itself.")
    approved_on = fields.Datetime(string="Approved on", readonly=True)
    origin = fields.Selection([('screen', "Entered"), ('repeat', "Repeated by itself")],
                              string="How", default='screen', required=True)

    _one_per_branch_and_week = models.Constraint(
        'unique (department_id, week_start)',
        "A branch has one roster week for each week: open the one already there.")

    @api.model
    def _retail_get(self, department, week_start, create=False):
        week = self.sudo().search([('department_id', '=', department.id),
                                   ('week_start', '=', week_start)], limit=1)
        if not week and create:
            week = self.sudo().create({'department_id': department.id, 'week_start': week_start})
        return week

    @api.model
    def _retail_stamp(self, department, week_start, origin='screen'):
        """The week approved: by whoever is acting, or by nobody when the repeat wrote it."""
        week = self._retail_get(department, week_start, create=True)
        week.write({
            'state': 'approved', 'plan': False, 'origin': origin,
            'approved_by_id': self.env.uid if origin == 'screen' else False,
            'approved_on': fields.Datetime.now(),
        })
        return week
