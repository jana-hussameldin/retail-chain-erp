"""Retail Chain's contract types.

Probation for the first three months from the hire date (work regulation, clause 9), then annual --
switched automatically, not left for somebody to remember. Part-time, seasonal/temporary, training
and open-ended are chosen by hand for the people they fit.

The stock types Odoo ships (Permanent, Temporary, Interim, Seasonal, Part-Time, Full-Time, Intern,
Student, Apprenticeship, Thesis, Statutory, Employee) are archived: ours cover the same ground in
the company's own terms, and two "part-time" entries in one picker would be a guess each time.
hr.contract.type has no `active` field of its own, so it is added here.
"""
import logging

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

STOCK_TYPES_TO_ARCHIVE = (
    "hr.contract_type_permanent",
    "hr.contract_type_temporary",
    "hr.contract_type_interim",
    "hr.contract_type_seasonal",
    "hr.contract_type_full_time",
    "hr.contract_type_part_time",
    "hr.contract_type_intern",
    "hr.contract_type_student",
    "hr.contract_type_apprenticeship",
    "hr.contract_type_thesis",
    "hr.contract_type_statutory",
    "hr.contract_type_employee",
)
PROBATION_MONTHS = 3


class HrContractType(models.Model):
    _inherit = "hr.contract.type"

    active = fields.Boolean(default=True)

    @api.model
    def _retail_hide_stock_contract_types(self):
        archived = 0
        for xmlid in STOCK_TYPES_TO_ARCHIVE:
            record = self.env.ref(xmlid, raise_if_not_found=False)
            if record and record.active:
                record.active = False
                archived += 1
        self.env["hr.version"]._retail_assign_contract_types()
        if archived:
            _logger.info("retail hr: archived %s stock contract types", archived)

    @api.model
    def _retail_companies_in_egypt(self):
        """Give Egypt to every company that has no country at all.

        hr's record rule shows a contract type only inside its own country, and every type here is
        Egypt's; no company had a country, so the Employment Types list and picker were empty for
        everybody but the superuser, admin and HR included. A company with a country is left as
        somebody set it."""
        egypt = self.env.ref("base.eg", raise_if_not_found=False)
        if not egypt:
            return 0
        companies = self.env["res.company"].sudo().with_context(active_test=False).search(
            [("partner_id.country_id", "=", False)])
        companies.write({"country_id": egypt.id})
        if companies:
            # The record rule's domain is cached with the countries it was first read with.
            self.env.registry.clear_cache()
            _logger.info("retail hr: set Egypt on %s companies with no country", len(companies))
        return len(companies)


class HrVersion(models.Model):
    _inherit = "hr.version"

    @api.model
    def _retail_contract_type_for(self, employee, on=None):
        """Probation within three months of the hire date, annual after. None when the hire date
        is not known -- the type is then left for HR rather than guessed."""
        hired = employee.sudo().hire_date
        if not hired:
            return None
        on = on or fields.Date.context_today(self)
        xmlid = "ar_hr.contract_type_probation" \
            if on < hired + relativedelta(months=PROBATION_MONTHS) else "ar_hr.contract_type_annual"
        return self.env.ref(xmlid, raise_if_not_found=False)

    @api.model
    def _retail_assign_contract_types(self):
        """Give every current version with no type, or a retired stock type, the one its hire date
        says. A type chosen by hand (part-time, seasonal...) is never touched."""
        ours_by_hand = [self.env.ref(x, raise_if_not_found=False) for x in (
            "ar_hr.contract_type_part_time", "ar_hr.contract_type_seasonal",
            "ar_hr.contract_type_training", "ar_hr.contract_type_open_ended")]
        keep = [t.id for t in ours_by_hand if t]
        Employee = self.env["hr.employee"].sudo()
        moved = 0
        for employee in Employee.search([]):
            version = employee.version_id.sudo()
            if not version or version.contract_type_id.id in keep:
                continue
            current = version.contract_type_id
            if current and current.active and current.id not in (
                    self.env.ref("ar_hr.contract_type_probation").id,
                    self.env.ref("ar_hr.contract_type_annual").id):
                continue
            wanted = self._retail_contract_type_for(employee)
            if not wanted and current and not current.active:
                wanted = self.env.ref("ar_hr.contract_type_annual")
            if wanted and wanted != current:
                version.contract_type_id = wanted
                moved += 1
        if moved:
            _logger.info("retail hr: set the contract type of %s employees", moved)
        return moved

    @api.model
    def _cron_retail_end_probation(self):
        """Every day: a probation contract whose three months are over becomes annual."""
        probation = self.env.ref("ar_hr.contract_type_probation", raise_if_not_found=False)
        annual = self.env.ref("ar_hr.contract_type_annual", raise_if_not_found=False)
        if not (probation and annual):
            return 0
        self._retail_assign_contract_types()
        today = fields.Date.context_today(self)
        passed = self.env["hr.employee"].sudo().search([
            ("version_id.contract_type_id", "=", probation.id),
            ("hire_date", "!=", False),
            ("hire_date", "<=", today - relativedelta(months=PROBATION_MONTHS)),
        ])
        for employee in passed:
            employee.version_id.sudo().contract_type_id = annual
            employee.message_post(body=self.env._(
                "Three months since the hire date: the probation contract is now annual (work "
                "regulation, clause 9)."))
        return len(passed)
