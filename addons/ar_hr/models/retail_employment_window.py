"""When a person was employed here, in one place.

The payslip pays the basic from the contract's start to its end, and attendance judged the days
from the hire date to the departure date: two answers, so a day one of them left out could still
be charged by the other. Everything that asks "was this person employed on that day" -- the
payslip's deductions, the day builder, the roster, the absence runs -- asks it here.
"""
from odoo import _, api, fields, models
from odoo.tools import format_date


class HrEmployeeEmploymentWindow(models.Model):
    _inherit = 'hr.employee'

    # Wherever somebody is listed -- a roster, a late branch -- whether they are still with us is
    # the first question. A status, not a date: the date itself is HR's.
    retail_employment_status = fields.Selection(
        [('working', "Still with us"), ('leaving', "Leaving"), ('left', "Has left")],
        string="Employment Status", compute='_compute_retail_employment_status',
        compute_sudo=True)

    # hired on the 8th, first contract from the 18th, and paid from the 18th, three days instead of
    # thirteen. Which date is right only HR knows, so the file says they differ.
    retail_hire_contract_mismatch = fields.Char(
        string="Hire Date Check", compute='_compute_retail_hire_contract_mismatch',
        compute_sudo=True, groups="hr.group_hr_user")

    @api.depends('hire_date', 'version_ids.contract_date_start')
    def _compute_retail_hire_contract_mismatch(self):
        for employee in self:
            starts = [day for day in employee.version_ids.mapped('contract_date_start') if day]
            first = min(starts) if starts else False
            hired = employee.hire_date
            employee.retail_hire_contract_mismatch = _(
                "Hired on %(hired)s, but the first contract starts on %(start)s. Pay starts on "
                "the later of the two: correct whichever is wrong.",
                hired=format_date(self.env, hired), start=format_date(self.env, first),
            ) if hired and first and hired != first else False

    def _compute_retail_employment_status(self):
        today = fields.Date.context_today(self)
        for employee in self:
            _start, end = employee._origin._retail_employment_window()                 if employee._origin else (False, False)
            if not employee.active or (end and end < today):
                employee.retail_employment_status = 'left'
            elif end:
                employee.retail_employment_status = 'leaving'
            else:
                employee.retail_employment_status = 'working'

    def _retail_employment_window(self):
        """(first day, last day) of this person's employment, either end False when not on file.

        The first day is the later of the hire date and the current contract's start: the
        payslip pays nothing before the contract starts, and nobody works here before being
        hired. The last day is the earlier of the departure date and the contract's end: the
        departure wizard and an accepted resignation write both, and either alone says the
        person is gone.
        """
        self.ensure_one()
        employee = self.sudo()
        version = employee.version_id
        starts = [day for day in (employee.hire_date, version.contract_date_start) if day]
        ends = [day for day in (employee.departure_date, version.contract_date_end) if day]
        return (max(starts) if starts else False, min(ends) if ends else False)

    def _retail_employed_on(self, day):
        """Whether `day` falls inside _retail_employment_window; an open end counts."""
        start, end = self._retail_employment_window()
        return (not start or day >= start) and (not end or day <= end)

    def _retail_leave_attendance(self):
        """What leaving means for the attendance side; ar_attendance fills it in. Here so that
        this module can call it on an accepted resignation without depending on that one."""
        return True

    def _retail_return_attendance(self, left_on, hr_user):
        """What coming back means for the attendance side (the terminal numbers given back on
        leaving); ar_attendance fills it in. `hr_user` is told what it could not do itself."""
        return True
