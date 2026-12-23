from odoo import _, api, fields, models

# Every branch company gets a default calendar for free the moment it is created -- Odoo copies
# whatever calendar the CURRENT company in the installing session was using at that instant, not a
# fixed template. That source is not the same shape in every database either: a single nine-to-five
# block a day in this project's production snapshot, three rows a day (morning, lunch, afternoon) on
# a from-scratch install where nothing has touched the group calendar yet. Stretching whichever rows
# happen to exist by a fixed number of hours reads that shape back in -- a split day comes out
# needing eighteen hours, not nine, because the extension lands on every row instead of the day as a
# whole. Replaced outright instead: six single-block days, Saturday through Thursday, unlinking
# whatever was there -- nine hours a branch, eight for Administration. Consistent with the house
# rule that nobody edits a field from Odoo's interface by hand, so there is no shape here worth
# trying to preserve. Administration used to be left on the default it was created with: Monday to
# Friday, eight hours, "Standard 40 hours/week". The owner: Administration works 48 hours, the
# branches 54. The branches' rows were already nine hours, but every calendar still carried the
# default's name, and the name is what the employee form shows -- so everybody read 40. This lives
# here rather than in ar_hr because it depends on branch_company_id: a branch has none until
# _retail_setup_branch_companies runs, and everything is still sharing the group's one company
# before that. Correcting by department.company_id at that earlier point corrupts the TEMPLATE every
# later branch copies its own calendar from, and Odoo refuses to create the branch company at all
# once two of its rows overlap. Guarding on branch_company_id already being set is what keeps this
# from running early.
ADMINISTRATION_BRANCH_CODE = 'L'
BRANCH_DAILY_HOURS = 9.0
ADMINISTRATION_DAILY_HOURS = 8.0
# Saturday through Thursday, Odoo's own numbering (0 = Monday): Friday (4) is the rest day
# everywhere else in this project defaults to, and is deliberately absent here too.
BRANCH_WORKING_DAYS = ('5', '6', '0', '1', '2', '3')
BRANCH_OPENING_HOUR = 9.0
# resource.calendar.name is a plain Char, not translatable, so it is written in the language the
# employee form is read in.
CALENDAR_NAME = "%(site)s — %(hours)d ساعة في الأسبوع"


class ResourceCalendar(models.Model):
    _inherit = 'resource.calendar'

    # Set once the branch template has been written over this calendar's rows. The correction ran on
    # every upgrade and put the template back over whatever HR had set since; now each branch
    # calendar is corrected once, the first upgrade after its company exists, and kept as HR leaves
    # it after that.
    retail_branch_hours_set = fields.Boolean(string="Branch Hours Applied", copy=False)


class HrDepartment(models.Model):
    _inherit = 'hr.department'

    def _retail_daily_hours(self):
        self.ensure_one()
        return ADMINISTRATION_DAILY_HOURS if self.branch_code == ADMINISTRATION_BRANCH_CODE             else BRANCH_DAILY_HOURS

    def _retail_calendar_name(self):
        self.ensure_one()
        site = "الإدارة" if self.branch_code == ADMINISTRATION_BRANCH_CODE else "الفروع"
        return CALENDAR_NAME % {'site': site,
                                'hours': self._retail_daily_hours() * len(BRANCH_WORKING_DAYS)}

    @api.model
    def _retail_branch_attendance_template(self, daily_hours=BRANCH_DAILY_HOURS):
        return [
            (0, 0, {
                'name': _("Working Day"), 'dayofweek': dow,
                'hour_from': BRANCH_OPENING_HOUR, 'hour_to': BRANCH_OPENING_HOUR + daily_hours,
                'day_period': 'morning',
            })
            for dow in BRANCH_WORKING_DAYS
        ]

    @api.model
    def _retail_correct_branch_calendar_hours(self):
        """Every branch's calendar is six single-block, nine-hour working days, Administration's
        six eight-hour ones, each named for its weekly total.

        Restricted to branches that already have their own company: one still sharing the group's
        company would have this function correcting the very calendar every other branch's own
        gets copied from. Compares the actual (dayofweek, hour_from, hour_to) rows against the
        template rather than counting or measuring them, so a calendar that already matches --
        the ordinary case on every run after the first -- is left untouched instead of being
        unlinked and recreated for nothing.

        The rows are written once per calendar (retail_branch_hours_set): after that they are
        HR's, and a later upgrade leaves a change made to them alone. The name
        is still put right on every run; it is what the employee form shows.
        """
        branches = self.search([
            ('branch_code', '!=', False),
            ('branch_company_id', '!=', False),
        ])
        for branch in branches:
            calendar = branch.branch_company_id.resource_calendar_id
            if not calendar:
                continue
            if not calendar.retail_branch_hours_set:
                template = self._retail_branch_attendance_template(
                    branch._retail_daily_hours())
                wanted = {(row[2]['dayofweek'], row[2]['hour_from'], row[2]['hour_to'])
                          for row in template}
                current = {(a.dayofweek, a.hour_from, a.hour_to) for a in calendar.attendance_ids}
                if current != wanted:
                    calendar.attendance_ids.unlink()
                    calendar.attendance_ids = template
                calendar.retail_branch_hours_set = True
            name = branch._retail_calendar_name()
            if calendar.name != name:
                calendar.name = name


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    def _retail_expected_calendar(self):
        """The Working Hours record this employee's branch should be on.

        Each branch, Administration included, has its own company's default calendar -- corrected
        by the function above -- once that company exists; empty for a branch that has not been
        split into its own company yet.
        """
        self.ensure_one()
        branch = self._retail_owning_branch()
        if not branch or not branch.branch_company_id:
            return self.env['resource.calendar']
        return branch.branch_company_id.resource_calendar_id

    @api.model
    def _retail_backfill_working_calendars(self):
        """Put every employee back on their own branch's calendar.

        Runs on install and on every upgrade (see retail_working_calendar_data.xml). The
        import that seeded this database left every branch employee on whichever calendar existed
        first -- Administration's, mostly -- rather than their own branch's. A no-op once
        everybody already matches, the same reasoning as the employee-code and national-ID
        backfills in ar_hr.

        Only what the import left behind is moved: no calendar, or one that is not the
        employee's branch company's -- another branch's, Administration's, the group's, a shared
        one of no company. A calendar of the employee's own branch
        company that is not its default is one HR chose (a part-timer's shorter hours), and it
        used to be undone on every upgrade.
        """
        for employee in self.sudo().with_context(active_test=False).search([('active', '=', True)]):
            expected = employee._retail_expected_calendar()
            if not expected or employee.resource_calendar_id == expected:
                continue
            current = employee.resource_calendar_id
            if current and current.company_id == expected.company_id:
                continue
            employee.resource_calendar_id = expected
