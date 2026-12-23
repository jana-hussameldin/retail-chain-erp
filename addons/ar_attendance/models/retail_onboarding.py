"""A new employee's first weeks, as a checklist that ticks itself.

Five things make a hire complete here: the hiring documents on file, a fingerprint number on a
terminal, a shift in the branch, a contract (type, wage, start date) and a decision on insurance.
Each is read from the record that already holds it -- nothing is ticked by hand twice -- and what
is missing shows on the employee's page and as a task for HR, who does every step.
"""
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models

ONBOARDING_DAYS = 90


class HrEmployeeOnboarding(models.Model):
    _inherit = 'hr.employee'

    retail_onboarding_open = fields.Boolean(
        compute='_compute_retail_onboarding', string="Onboarding not finished")
    retail_onboarding_progress = fields.Char(
        compute='_compute_retail_onboarding', string="Onboarding")
    retail_onboarding_html = fields.Html(
        compute='_compute_retail_onboarding', sanitize=False)

    def _retail_hired_on(self):
        self.ensure_one()
        employee = self.sudo()
        return employee.hire_date or employee.create_date.date()

    def _retail_is_new_hire(self):
        self.ensure_one()
        return self._retail_hired_on() >= fields.Date.context_today(self) - timedelta(
            days=ONBOARDING_DAYS)

    def _retail_onboarding_steps(self):
        """[(key, label, done, who)] for this employee, read in sudo: a manager sees the
        checklist of their own people without reading their contract or insurance fields."""
        self.ensure_one()
        employee = self.sudo()
        policy = employee._retail_policy()
        has_shift = bool(policy and policy.shift_policy == 'fixed') or bool(
            self.env['retail.shift.roster'].sudo().search_count([
                ('employee_id', '=', employee.id),
                ('date', '>=', self._retail_hired_on() - timedelta(days=7))]))
        contract = bool(employee.contract_date_start and employee.wage
                        and employee.contract_type_id)
        return [
            ('documents', _("Hiring documents on file"),
             bool(employee.retail_documents_complete), _("HR")),
            ('fingerprint', _("Fingerprint number on a terminal"),
             bool(employee.enrolment_ids), _("HR")),
            ('shift', _("A shift in the branch"), has_shift, _("HR")),
            ('contract', _("Contract: type, wage and start date"), contract, _("HR")),
            # No insurance step: nobody is insured yet and the owner keeps the status optional until
            # insurance starts. A step every new hire fails would only teach HR to ignore the list.
        ]

    @api.depends_context('uid')
    def _compute_retail_onboarding(self):
        for employee in self:
            if not employee.id or not employee._retail_is_new_hire():
                employee.retail_onboarding_open = False
                employee.retail_onboarding_progress = False
                employee.retail_onboarding_html = False
                continue
            steps = employee._retail_onboarding_steps()
            done = sum(1 for _key, _label, ok, _who in steps if ok)
            employee.retail_onboarding_open = done < len(steps)
            employee.retail_onboarding_progress = _(
                "%(done)s of %(total)s", done=done, total=len(steps))
            rows = Markup('').join(
                Markup('<li style="list-style: none; margin: 2px 0">'
                       '<i class="fa %s me-2" style="color: %s"></i>%s '
                       '<span class="text-muted">(%s)</span></li>') % (
                    'fa-check-circle' if ok else 'fa-circle-o',
                    '#2f9e63' if ok else '#c98a1e', label, who)
                for _key, label, ok, who in steps)
            employee.retail_onboarding_html = Markup(
                '<ul style="padding: 0; margin: 0">%s</ul>') % rows

    @api.model
    def _retail_onboarding_pending(self, step_keys=None):
        """New hires with something still missing -- one of `step_keys` if given.

        Read in bulk: one query for the shifts of everybody considered, one policy
        per department, the rest prefetched -- it runs on every dashboard open, and one query per
        person made the board wait a second and more."""
        today = fields.Date.context_today(self)
        domain = [('create_date', '>=', fields.Datetime.now() - timedelta(days=ONBOARDING_DAYS + 30))]
        employees = self.sudo().search(domain).filtered(
            lambda e: e._retail_hired_on() >= today - timedelta(days=ONBOARDING_DAYS))
        if not employees:
            return self.browse()
        rostered = {employee.id for [employee] in self.env['retail.shift.roster'].sudo()
                    ._read_group([('employee_id', 'in', employees.ids),
                                  ('date', '>=', today - timedelta(days=ONBOARDING_DAYS + 7))],
                                 ['employee_id'])}
        fixed = {}
        wanted = set(step_keys) if step_keys else None
        pending = self.browse()
        for employee in employees:
            department = employee.department_id
            if department.id not in fixed:
                policy = employee._retail_policy()
                fixed[department.id] = bool(policy and policy.shift_policy == 'fixed')
            missing = {key for key, ok in (
                ('documents', employee.retail_documents_complete),
                ('fingerprint', employee.enrolment_ids),
                ('shift', fixed[department.id] or employee.id in rostered),
                ('contract', employee.contract_date_start and employee.wage
                 and employee.contract_type_id)) if not ok}
            if missing and (wanted is None or missing & wanted):
                pending |= employee
        return pending


class RetailResignationShifts(models.Model):
    """No shift after the last working day: listed on the leaving checklist. The clearance runs
    Odoo's departure wizard, which removes them (HrDepartureWizardAttendance), so the absence
    check never marks a person who has gone."""
    _inherit = 'retail.resignation'

    def _retail_rostered_after(self):
        self.ensure_one()
        return self.env['retail.shift.roster'].sudo().search([
            ('employee_id', '=', self.employee_id.id),
            ('date', '>', self.last_working_day)]) if self.last_working_day else \
            self.env['retail.shift.roster']

    def _retail_exit_checks(self):
        checks = super()._retail_exit_checks()
        after = self._retail_rostered_after()
        return checks + [(_("No shifts after the last working day"), not after,
                          _("%(count)s rostered day(s), removed on clearance", count=len(after))
                          if after else "")]
