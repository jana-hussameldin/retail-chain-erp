import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import api, fields, models

# Moved on by retail_roster_version on every change the late-roster answer reads.
ROSTER_VERSION_KEY = 'retail_roster_version'

_logger = logging.getLogger(__name__)


class HrDepartment(models.Model):
    """A branch's own weekly-roster deadline: the reminder and the escalation.

    Owner's rule: next week's plan is due 24 hours before the current one ends. A
    branch that has not entered it gets a reminder at 48 hours, and at 24 hours HR and the branch's
    own manager in the reporting chain are told too -- read off `manager_id.parent_id`, never a
    named person, because the chain is what changes when somebody is appointed or moves branches.

    A week that starts with nothing entered stays empty: its people have no shift, and their days
    are read from the scans and go to HR (retail.attendance.day, the no-shift days). Last week
    used to be copied forward onto it, and the owner ended that: the copy put Mariouteya back on the shifts of an
    old import the same hour they were deleted.
    """
    _inherit = 'hr.department'

    @api.model_create_multi
    def create(self, vals_list):
        departments = super().create(vals_list)
        self.env['retail.attendance.month.close']._retail_refresh_scopes(departments)
        return departments

    def write(self, vals):
        result = super().write(vals)
        if 'parent_id' in vals:
            self.env['retail.attendance.month.close']._retail_refresh_scopes(self)
        return result

    retail_roster_reminder_sent_for = fields.Date(
        string="Roster Reminder Sent For", copy=False,
        help="The week this branch's 48-hour reminder was last sent for. Cleared once the week "
             "is entered, so the same week never reminds twice and a later week reminds again.")
    retail_roster_escalation_sent_for = fields.Date(
        string="Roster Escalation Sent For", copy=False,
        help="The week this branch's 24-hour escalation (HR and the reporting chain) was last "
             "sent for.")
    # Set from the shift entry screen's «same as last week», cleared there.
    retail_roster_repeats = fields.Boolean(
        string="Roster Repeats Every Week", copy=False,
        help="Each week's roster is written for this branch from the week before it, day by day, "
             "when HR would otherwise be reminded to enter it: the same shift and the same day "
             "off for everybody, until HR change it or switch this off. Only what somebody "
             "entered is repeated, never a copy the system made on a missed deadline.")

    # ------------------------------------------------------------------ the deadline itself

    @api.model
    def _retail_roster_timezone(self):
        name = (self.env['ir.config_parameter'].sudo().get_param('ar_attendance.timezone')
               or 'Africa/Cairo').strip()
        try:
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 -- a typo in the parameter must not stop the cron
            return ZoneInfo('Africa/Cairo')

    def _retail_roster_missing(self, week_start):
        """The branch's people with any day of the week left out of the roster.

        Entered means every day of it, for every person: a branch that
        entered one day for nine people, or a full week for two people out of nine, counted as
        entered, and was told nothing. Not counted: the senior management, whom no roster covers,
        anybody HR marked as not expected at the terminals, and anybody hired after the week."""
        self.ensure_one()
        week_end = week_start + timedelta(days=6)
        people = self.env['hr.employee'].sudo().search([
            ('department_id', 'child_of', self.id),
            ('retail_is_executive', '=', False),
            ('no_fingerprint_expected', '=', False),
            '|', ('hire_date', '=', False), ('hire_date', '<=', week_end),
        ])
        if not people:
            return people
        groups = self.env['retail.shift.roster'].sudo()._read_group(
            [('employee_id', 'in', people.ids),
             ('date', '>=', week_start), ('date', '<=', week_end)],
            ['employee_id'], ['date:count_distinct'])
        full = {employee.id for employee, days in groups if days >= 7}
        return people.filtered(lambda employee: employee.id not in full)

    @api.model
    def _retail_check_roster_deadlines(self):
        """The cron entry point: one pass over every branch."""
        Roster = self.env['retail.shift.roster'].sudo()
        tz = self._retail_roster_timezone()
        now = datetime.now(tz)
        current_week_start = Roster._snap_to_saturday(now.date())
        next_week_start = current_week_start + timedelta(days=7)
        deadline = datetime.combine(next_week_start, time.min, tzinfo=tz) - timedelta(hours=24)
        reminder_at = deadline - timedelta(hours=24)

        branches = self.sudo().search(
            self.env['hr.department']._retail_branches_domain())._retail_weekly_roster()
        # Each branch in its own savepoint: one branch whose copied week fails to build used to
        # roll back every other branch's reminders, escalations and copy-forward with it, every
        # hour, so the branches after it in the loop were never copied forward at all.
        for branch in branches:
            try:
                with self.env.cr.savepoint():
                    branch._retail_check_own_roster_deadline(
                        now, current_week_start, next_week_start, deadline, reminder_at)
            except Exception:  # noqa: BLE001
                # A rolled-back savepoint leaves the ORM cache holding what was undone.
                self.env.invalidate_all()
                _logger.exception("retail roster deadline: branch %s could not be checked",
                                  branch.id)

    def _retail_check_own_roster_deadline(self, now, current_week_start, next_week_start,
                                              deadline, reminder_at):
        self.ensure_one()
        # A branch whose roster repeats is written at the moment it would have been reminded,
        # before the reminder is weighed: only whoever has nothing to repeat is still missing.
        if self.retail_roster_repeats and now >= reminder_at:
            self.env['retail.shift.roster']._retail_repeat_week(
                self, current_week_start, next_week_start)
        if not self._retail_roster_missing(next_week_start):
            # Entered since the last pass -- clear the flags so the next cycle starts fresh.
            if self.retail_roster_reminder_sent_for or self.retail_roster_escalation_sent_for:
                self.write({'retail_roster_reminder_sent_for': False,
                           'retail_roster_escalation_sent_for': False})
        elif now >= deadline:
            if self.retail_roster_escalation_sent_for != next_week_start:
                self._retail_escalate_roster(next_week_start)
                self.write({'retail_roster_escalation_sent_for': next_week_start})
        elif now >= reminder_at:
            if self.retail_roster_reminder_sent_for != next_week_start:
                self._retail_remind_roster(next_week_start)
                self.write({'retail_roster_reminder_sent_for': next_week_start})

    # ------------------------------------------------------------------ who hears about it

    def _retail_roster_partners(self):
        """HR, who enter every branch's roster: a branch has no login."""
        return self.env['res.users'].sudo().search(
            [('group_ids', 'in', self.env.ref('hr.group_hr_user').id)]).partner_id

    def _retail_arabic_env(self):
        """In Arabic whoever runs it: the cron's user is en_US, and the chatter is read in
        Arabic. A database without Arabic (the CI's) keeps its own language rather than fail."""
        if 'ar_001' in dict(self.env['res.lang'].get_installed()):
            return self.with_context(lang='ar_001').env
        return self.env

    def _retail_remind_roster(self, week_start):
        self.ensure_one()
        partners = self._retail_roster_partners()
        if not partners:
            return
        self.message_post(
            body=self._retail_arabic_env()._("Reminder: %(branch)s has not entered the whole roster for the week starting "
                   "%(week)s yet. The week starts on Saturday and the roster is due 24 hours "
                   "before it; after that only HR or operations can enter it.",
                   branch=self.name, week=week_start),
            partner_ids=partners.ids)

    def _retail_escalate_roster(self, week_start):
        self.ensure_one()
        partners = self._retail_roster_partners()
        if not partners:
            return
        self.message_post(
            body=self._retail_arabic_env()._("%(branch)s missed the roster deadline for the week starting %(week)s: it "
                  "is locked now, and only HR or operations can enter it. If the week starts with "
                  "nothing entered, its people have no shift: their days go to HR from the scans.",
                  branch=self.name, week=week_start),
            partner_ids=partners.ids)
        self._retail_tell_roster_missed(week_start)

    def _retail_tell_roster_missed(self, week_start):
        """The deadline has passed with no roster: the operations manager and HR hear it in their
        chat. Once per branch and week -- the caller already sends the
        escalation only once."""
        self.ensure_one()
        groups = [self.env.ref(xmlid, raise_if_not_found=False)
                  for xmlid in ('ar_hr.group_operations_manager', 'hr.group_hr_user')]
        users = self.env['res.users'].sudo().browse()
        for group in filter(None, groups):
            users |= group.sudo().user_ids
        Board = self.env['retail.task.board']
        for user in users.filtered(lambda u: u.active and not u.share and not u._is_system()):
            env = Board.with_user(user).with_context(lang=user.lang or 'ar_001').env
            try:
                # The savepoint is what lets the others go on: a database error inside the chat
                # would otherwise leave the whole transaction aborted after the except.
                with self.env.cr.savepoint():
                    Board._retail_chat(user, env._(
                        "The roster deadline has passed: the roster of %(branch)s for the week "
                        "starting %(week)s is not wholly entered. Please complete it.",
                        branch=self.name, week=week_start), push={
                            'title': env._("Retail Chain · %(branch)s has no roster",
                                           branch=self.name),
                            'body': env._("Week starting %(week)s. Please complete it.",
                                          week=week_start),
                        })
            except Exception:  # noqa: BLE001 -- one person's chat must not stop the others
                _logger.exception("Late roster: telling %s of %s failed.", user.login, self.name)

    # ------------------------------------------------------------------ the dashboard card

    @api.model
    def _retail_branches_without_next_week_roster(self):
        """Branches whose current, already-started week is not wholly entered -- what the
        dashboard's own card counts and opens."""
        Roster = self.env['retail.shift.roster'].sudo()
        tz = self._retail_roster_timezone()
        current_week_start = Roster._snap_to_saturday(datetime.now(tz).date())
        branches = self.sudo().search(self._retail_branches_domain())._retail_weekly_roster()
        return branches.filtered(lambda b: b._retail_roster_missing(current_week_start))

    @api.model
    def _retail_late_roster_weeks(self):
        """{branch: week} for every branch that missed its roster deadline -- the one answer My
        Tasks and the dashboard read.

        Missed means past the deadline (24 hours before the Saturday the week starts) with
        somebody's week not wholly entered: the week that has started, or next week once its
        deadline has gone. It used to be "no roster at all", which let a branch that entered one
        day pass, and it counted next week as late a day before its deadline. Administration
        works one fixed shift and is never late.

        Answered once per transaction while nothing it reads changes: one call to My Tasks asked
        it three or four times over, two to four queries a branch each. Every
        write to a roster, an employee or a department starts a new answer (ROSTER_VERSION_KEY)."""
        key = ('retail_late_roster_weeks', datetime.now().strftime('%Y-%m-%d %H:%M'),
               self.env.cr.cache.get(ROSTER_VERSION_KEY, 0))
        cache = self.env.cr.cache
        if key not in cache:
            cache[key] = {branch.id: week
                          for branch, week in self._retail_late_roster_weeks_uncached().items()}
        return {self.sudo().browse(branch_id): week for branch_id, week in cache[key].items()}

    @api.model
    def _retail_late_roster_weeks_uncached(self):
        Roster = self.env['retail.shift.roster'].sudo()
        tz = self._retail_roster_timezone()
        current = Roster._snap_to_saturday(datetime.now(tz).date())
        upcoming = current + timedelta(days=7)
        next_missed = datetime.now(tz) >= Roster._retail_week_deadline(upcoming)
        late = {}
        branches = self.sudo().search(self._retail_branches_domain())._retail_weekly_roster()
        for branch in branches:
            if branch._retail_roster_missing(current):
                late[branch] = current
            elif next_missed and branch._retail_roster_missing(upcoming):
                late[branch] = upcoming
        return late

    @api.model
    def _retail_late_roster_branches(self):
        return self.browse([branch.id for branch in self._retail_late_roster_weeks()])

    def _retail_weekly_roster(self):
        """The departments that work from a weekly roster. Administration works one fixed shift
        that never changes, so it has no week to enter and no deadline to
        miss, and neither the reminders nor the dashboard card may count it."""
        Policy = self.env['retail.branch.policy'].sudo()
        fixed = Policy.search([('department_id', 'in', self.ids),
                               ('shift_policy', '=', 'fixed')]).department_id
        return self - fixed

    def action_retail_enter_roster(self):
        """Straight to the missing week for this branch. The dashboard card lists branches, and
        what a person clicking one of them came to do is fill in its roster -- the branch's
        settings form was never the answer to "this branch has no roster". It opens the one entry
        screen, names swept onto shifts, on this branch and week."""
        self.ensure_one()
        Roster = self.env['retail.shift.roster']
        week_start = Roster._snap_to_saturday(
            datetime.now(self._retail_roster_timezone()).date())
        action = self.env['ir.actions.actions']._for_xml_id('ar_attendance.action_shift_entry')
        action['params'] = {'department_id': self.id,
                            'week_start': fields.Date.to_string(week_start)}
        return action
