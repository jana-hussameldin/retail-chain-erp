"""Put the records that already exist into the company their branch just became.

WHY THIS IS NOT OPTIONAL
The moment a branch department belongs to company N while its employees still belong to company 1,
Odoo's own _check_company constraints start refusing writes, and its multi-company record rules
start hiding rows from people who should see them. Creating the companies without this step does
not leave the system unchanged -- it leaves it broken in a way that surfaces as "the employee
disappeared", which is the least legible failure available.

WHY EXISTING USERS ARE GIVEN EVERY BRANCH
Restricting somebody is a decision with a name on it. Deploying a change that silently narrows
what nine people can see is not that decision, it is an outage that looks like a permissions bug.
So every user who could see everything before can still see everything after, and narrowing an
individual is a deliberate edit on their form afterwards -- which is the feature that was asked
for, made available rather than applied to everybody at once.

WHY THIRTEEN MODELS GET A RULE AND NOT A COLUMN
The obvious move is to add company_id to every model that has department_id and backfill it. That
is 13 new columns and a rewrite of 5196 punches, 1258 attendances and 1776 daily rows, and it
creates a second place a record's branch is written down -- which can then disagree with
department_id, the field every existing rule already filters on. Reading through the department
instead means there is one answer, it is the one already in use, and there is nothing to migrate.
"""
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)

# Everything that carries department_id and therefore already knows its branch. The rules that
# scope these by company are declared in security/branch_company_rules.xml against this same list.
DEPARTMENT_SCOPED_MODELS = (
    'retail.attendance.punch',
    'retail.attendance.day',
    'retail.attendance.month.close',
    'retail.biometric.device',
    'retail.device.enrolment',
    'retail.branch.policy',
    'retail.shift.roster',
    'retail.overtime.exception',
    'ar.daily.attendance',
    'hr.attendance',
)


class BranchAlignment(models.AbstractModel):
    _name = 'retail.branch.alignment'
    _description = "One-time alignment of existing records onto their branch company"

    # Set once the move onto branch companies has widened the users who existed at the time. The
    # widening is a one-time courtesy at the cutover, and only this marker can tell "already done"
    # from "never done": the companies and the users look the same either way.
    _EXISTING_USERS_WIDENED = 'ar_branch_management.existing_users_widened'

    @api.model
    def _align_everything(self):
        self._align_employees()
        self._align_employee_locations()
        self._align_work_contacts()
        self._align_owned_records()
        self._widen_existing_users()
        self._widen_role_users()

    @api.model
    def _align_employee_locations(self):
        """Post every existing employee to the work location and address of their branch.

        The company move above was there from the first cutover; posting people to their branch's
        door was not, so the whole workforce carried an empty work location and read RETAIL --
        the group -- as their work address. This backfills the same placement a new hire now gets
        on create, walking up from the section they sit in, and touches only what is still wrong,
        so anyone HR has posted by hand is left alone.
        """
        employees = self.env['hr.employee'].sudo().with_context(active_test=False).search([])
        moved = 0
        for employee in employees:
            values = {}
            company = employee.company_id
            if company and company.partner_id and employee.address_id != company.partner_id:
                values['address_id'] = company.partner_id.id
            if employee.department_id:
                location = employee.department_id._retail_owning_work_location()
                if location and employee.work_location_id != location:
                    values['work_location_id'] = location.id
            if values:
                employee.write(values)
                moved += 1
        _logger.info("retail: %d employee(s) posted to their branch address and location",
                     moved)
        return moved

    @api.model
    def _align_employees(self):
        """An employee belongs to the company their department became."""
        employees = self.env['hr.employee'].sudo().with_context(active_test=False).search(
            [('department_id', '!=', False)])
        moved = 0
        for employee in employees:
            # The same walk new employees get, so a person in a sub-department is backfilled
            # exactly where a new one would be created. Two answers to "which branch is this"
            # is how a backfill and the live behaviour drift apart.
            company = employee.department_id._retail_owning_branch_company()
            if company and employee.company_id != company:
                # hr.employee delegates to hr.version, so the version travels with it; writing the
                # employee is what keeps the two consistent rather than moving them separately.
                employee.company_id = company
                moved += 1
        _logger.info("retail: %d employee(s) moved onto their branch company", moved)
        return moved

    @api.model
    def _align_owned_records(self):
        """Our own models that already carry company_id, moved to match their department."""
        moved = {}
        for model_name, field in (('retail.salary.charge', 'department_id'),
                                  ('retail.travel.allowance.request', 'department_id'),
                                  ('retail.payroll.summary', 'department_id')):
            if model_name not in self.env:
                continue
            records = self.env[model_name].sudo().with_context(active_test=False).search([])
            count = 0
            for record in records:
                department = record[field]
                company = department._retail_owning_branch_company() or department.company_id
                if company and record.company_id != company:
                    record.company_id = company
                    count += 1
            if count:
                moved[model_name] = count

        # Payslips follow their employee, which has just been moved.
        payslips = self.env['hr.payslip'].sudo().search([]) if 'hr.payslip' in self.env else None
        if payslips:
            count = 0
            for payslip in payslips:
                company = payslip.employee_id.company_id
                if company and payslip.company_id != company:
                    payslip.company_id = company
                    count += 1
            if count:
                moved['hr.payslip'] = count

        _logger.info("retail: records moved onto their branch company: %s", moved or 'none')
        return moved

    @api.model
    def _align_work_contacts(self):
        """Every employee's work contact sits in the company the employee sits in."""
        employees = self.env['hr.employee'].sudo().with_context(active_test=False).search(
            [('work_contact_id', '!=', False)])
        moved = employees._retail_place_work_contact_in_company()
        _logger.info("retail: %d work contact(s) moved into their employee's branch company",
                     moved)
        return moved

    @api.model
    def _widen_existing_users(self):
        """Everybody who could see everything still can. Narrowing is a separate, deliberate act.

        Once, at the move onto branch companies. It used to run on every upgrade and widened every
        login to every branch each time, so one set to its own branch could read every other
        branch's staff again the morning after a deploy.
        """
        parameter = self.env['ir.config_parameter'].sudo()
        if parameter.get_param(self._EXISTING_USERS_WIDENED):
            return 0
        branch_companies = self.env['hr.department'].sudo().search(
            [('branch_company_id', '!=', False)]).mapped('branch_company_id')
        if not branch_companies:
            return 0
        users = self.env['res.users'].sudo().search([('share', '=', False)])
        widened = 0
        for user in users:
            missing = branch_companies - user.company_ids
            if missing:
                user.company_ids = [(4, company.id) for company in missing]
                widened += 1
        parameter.set_param(self._EXISTING_USERS_WIDENED, '1')
        _logger.info("retail: %d existing user(s) granted every branch, so nothing they could "
                     "see yesterday disappeared today", widened)
        return widened

    @api.model
    def _narrow_one_branch_roles(self):
        """Take the other branches back from every login whose roles are about one branch.

        House rule 10: a team leader or branch accountant sees nothing of
        another branch. Every upgrade before this one widened every login to every branch, so on a
        database that has been upgraded since the cutover the team leaders and branch accountants
        hold all of them. Each is narrowed to the branch their employee record sits in, and keeps
        any company that is not a branch. Nobody holding a role that spans the branches is touched,
        and a login whose branch cannot be told is left as it is and named in the log for HR to set
        by hand.
        """
        branch_companies = self.env['hr.department'].sudo().search(
            [('branch_company_id', '!=', False)]).mapped('branch_company_id')
        if not branch_companies:
            return 0
        narrowed = 0
        for user in self.env['res.users'].sudo().search([('share', '=', False)]):
            if not user._retail_holds_only_one_branch():
                continue
            own = user._retail_own_branch_companies()
            if not own:
                _logger.warning(
                    "retail: %s holds a one-branch role but no branch is on file for it; "
                    "its allowed branches were left as they are", user.login)
                continue
            extra = (user.company_ids & branch_companies) - own
            if not extra:
                continue
            values = {'company_ids': [(3, company.id) for company in extra]
                      + [(4, company.id) for company in own - user.company_ids]}
            if user.company_id in extra:
                values['company_id'] = own[0].id
            user.write(values)
            narrowed += 1
            _logger.info("retail: %s narrowed to %s; %s taken away", user.login,
                         ', '.join(own.mapped('name')), ', '.join(extra.mapped('name')))
        return narrowed

    @api.model
    def _widen_role_users(self):
        """HR, the Operations Manager, and the CEO reach every branch on every upgrade, not only
        the moment they are promoted. res.users.write already does this reactively when a
        role is granted; this is the safety net for whoever already held the role before this
        code existed, run every time the same way _retail_setup_branch_companies is."""
        users = self.env['res.users'].sudo().search([('share', '=', False)])
        users._retail_widen_to_every_branch()
