import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .retail_payroll_law import INSURANCE_DEFAULTS, INSURANCE_PARAM

_logger = logging.getLogger(__name__)


class RetailInsuranceSettings(models.TransientModel):
    """The social insurance figures, on one screen HR keeps.

    The bounds used to be one pair per year, and January's payslips were to be refused until
    somebody set the new year's. The owner's answer: the figures carry on as they are, and when
    the Authority or the law changes them, HR changes them here. They apply only to the employees
    marked insured on their file. A confirmed payslip keeps the figures it was confirmed on; an
    open one takes the new ones on its next compute.
    """
    _name = 'retail.insurance.settings'
    _description = "Social Insurance Settings"

    wage_min = fields.Float(
        string="Minimum Insurance Wage", required=True, digits=(16, 2),
        help="The lowest monthly wage insurance is computed on. An insured employee registered on "
             "less is insured on this.")
    wage_max = fields.Float(
        string="Maximum Insurance Wage", required=True, digits=(16, 2),
        help="The highest monthly wage insurance is computed on. An insured employee registered on "
             "more is insured on this.")
    employee_rate = fields.Float(
        string="Employee Share (%)", required=True, digits=(5, 2),
        help="Deducted from the employee's pay, as a percentage of the insurance wage.")
    employer_rate = fields.Float(
        string="Company Share (%)", required=True, digits=(5, 2),
        help="Paid by the company on top of the pay, as a percentage of the insurance wage. Not "
             "deducted from the employee and not shown on the employee's payslip.")
    last_change = fields.Char(string="Last Changed", compute='_compute_last_change')

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        current = self.env['retail.payroll.law']._insurance_settings()
        values.update({key: value for key, value in current.items() if key in fields_list})
        return values

    def _compute_last_change(self):
        parameter = self.env['ir.config_parameter'].sudo().search(
            [('key', 'in', [INSURANCE_PARAM % key for key in INSURANCE_DEFAULTS])],
            order='write_date desc', limit=1)
        text = _("Last changed by %(name)s on %(day)s", name=parameter.write_uid.name,
                 day=fields.Date.to_string(parameter.write_date)) if parameter else False
        for settings in self:
            settings.last_change = text

    @api.constrains('wage_min', 'wage_max', 'employee_rate', 'employer_rate')
    def _check_figures(self):
        for settings in self:
            if settings.wage_min <= 0 or settings.wage_max <= settings.wage_min:
                raise ValidationError(_(
                    "The maximum insurance wage must be above the minimum, and the minimum above "
                    "zero."))
            for rate in (settings.employee_rate, settings.employer_rate):
                if not 0 < rate < 100:
                    raise ValidationError(_(
                        "A share is a percentage of the insurance wage: above 0 and below 100."))

    def action_save(self):
        self.ensure_one()
        if not self.env.user.has_group('ar_payroll.group_payroll_officer'):
            raise AccessError(_("Only HR changes the social insurance settings."))
        parameters = self.env['ir.config_parameter'].sudo()
        figures = {key: self[key] for key in INSURANCE_DEFAULTS}
        for key, value in figures.items():
            parameters.set_param(INSURANCE_PARAM % key, repr(value))
        _logger.info("retail payroll: %s set the social insurance settings to %s",
                     self.env.user.login, figures)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success',
                'message': _("Saved. Open payslips take the new figures on their next compute; "
                             "confirmed payslips keep theirs."),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
