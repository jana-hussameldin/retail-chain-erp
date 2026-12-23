import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class HrAttendance(models.Model):
    """Keep Odoo's own sample-data loader out of this database.

    The Attendances list is empty here and will stay empty until pairing is built, so hr_attendance
    renders its onboarding helper -- and that helper offers a "Load sample data" button wired to
    `hr_attendance.action_load_demo_data`. It is entirely user-initiated: nothing loads by itself,
    no flag or context triggers it. Somebody clicked it.

    Clicking it in *this* database cannot succeed, and the reason is our own doing:

        hr.attendance._load_demo_data
          -> hr.employee._load_scenario (extended by hr_skills)
             -> hr/data/scenarios/hr_scenario.xml -> private_phone "+1 555-555-5757"
                -> ar_hr._check_egyptian_phone_numbers rejects it

    Our Egyptian mobile rule (^01\\d{9}$) makes Odoo's Belgian/American demo employees impossible
    to create, so the load dies part-way through a multi-file convert. That is a good outcome
    badly delivered: we do not want the sample data, but a half-applied scenario and a traceback
    naming hr_skills is a poor way to say so.

    Two layers here, because the button and the action are reachable separately:

    1. `has_demo_data` returns True, so the helper never renders the button at all. This is the
       supported hook -- the template gates the whole block on it.
    2. `_load_demo_data` refuses with an explanation, so the server action being reached another
       way (a bookmarked URL, developer mode, a future onboarding path) says what happened rather
       than failing somewhere inside another module's scenario file.
    """
    _inherit = 'hr.attendance'
    # Its «الفروع» side panel lists every branch (ar_hr, retail_branch_panel).
    _retail_branch_panel_fields = ('department_id',)

    retail_shift_day = fields.Date(
        string='Shift Day', index=True, readonly=True, copy=False,
        help="The working day this record belongs to, which is not always the calendar date of "
             "the check-in. An evening shift running 16:00 to 01:00 produces a record whose "
             "check-out falls on the following date but whose shift day is the day it started, so "
             "that one night of work is one day in every report.",
    )
    retail_day_id = fields.Many2one(
        'retail.attendance.day', string='Attendance Day', index=True, readonly=True,
        ondelete='set null', copy=False,
        help="The evaluated working day this record was counted under. Set when attendance days "
             "are built; clearing it does not affect the attendance itself.",
    )

    # As the system: the contract dates are payroll's to read, and HR and operations opening the
    # attendance list hit an AccessError for a field that only says whether one is on file.
    expected_hours_unknown = fields.Boolean(
        compute='_compute_expected_hours_unknown', compute_sudo=True,
        string="Expected Hours Unknown",
        help="True when this employee has no contract start date, which means the system has no basis "
             "for how many hours were expected -- so every hour worked is counted as extra.",
    )

    def _retail_restore_worked_hours(self):
        """Work out again the hours of those among these with a check-in and a later check-out
        that read none. 184 attendances of 18 people,
        each new and their old scans paired soon after they were linked, read 0:00 between
        September and November; worked out again they were right, and the moment they went
        wrong could not be found again. The day reads its hours from here, so it asks first."""
        lost = self.filtered(lambda a: a.check_in and a.check_out and a.check_out > a.check_in
                             and not a.worked_hours)
        if not lost:
            return lost
        _logger.warning("retail attendance: worked hours were 0 on %s, worked out again",
                        lost.ids)
        lost = lost.sudo()
        self.env.add_to_compute(self._fields['worked_hours'], lost)
        lost.flush_recordset(['worked_hours'])
        return lost

    def _update_overtime(self, attendance_domain=None):
        """Odoo's own overtime engine, switched off. Its menus were already
        gone, but on every attendance written it still deleted and rebuilt its overtime lines
        from its own default rules -- work for nothing, and overtime figures that disagree with
        ours (retail_overtime_*), which are the only ones anything reads."""
        return

    @api.depends('employee_id')
    def _compute_expected_hours_unknown(self):
        for attendance in self:
            attendance.expected_hours_unknown = not attendance.employee_id.contract_date_start

    @api.depends('worked_hours', 'overtime_hours')
    def _compute_expected_hours(self):
        """Never report a negative expectation, and never dress an absent one as a real number.

        Odoo computes this as worked minus overtime. The overtime rules read their baseline from
        the contract, so an employee with no contract start date has an expected figure of nothing
        at all -- and the subtraction then lands on a floating point residue that renders as
        "-0.00". A small negative number in an hours column reads as a real measurement, and this
        one is the opposite: it means nothing was measured.

        So it is pinned to zero, and expected_hours_unknown carries the fact that the zero is an
        absence rather than a value. The views show that instead of the figure.
        """
        super()._compute_expected_hours()
        for attendance in self:
            if not attendance.employee_id.contract_date_start:
                attendance.expected_hours = 0.0
            elif -0.01 < attendance.expected_hours < 0.0:
                attendance.expected_hours = 0.0

    @api.model
    def has_demo_data(self):
        # Reported as "already has demo data" rather than "wants demo data". The field this
        # question really asks on our behalf is "should the sample-data offer be shown", and the
        # answer here is permanently no: this database carries real punches from real terminals.
        return True

    def _load_demo_data(self):
        raise UserError(_(
            "Sample attendance data is disabled on this system.\n\n"
            "This database holds real punches collected from the branch terminals, and the "
            "sample scenario would add fictional employees alongside them. It also cannot load "
            "here: the demo employees carry non-Egyptian phone numbers, which this system rejects."
        ))
