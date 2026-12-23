from odoo import fields, models


class RetailTravelAllowanceRequest(models.Model):
    """The link back from a travel allowance to the payslip that actually paid it.

    The travel module deliberately knows nothing about payroll -- it is about journeys, tickets
    and approvals, and it was built outside the salary structure on purpose. So the link lives
    here, in the module that has both models in view, rather than making travel depend on payroll
    for one field.

    It exists to make double payment impossible rather than merely unlikely. An allowance can be
    disbursed two ways -- HR pressing Mark Paid on the request, or a payslip carrying it -- and
    both routes move the request to `paid`. Whichever happens first, the other finds a request
    that is no longer `approved` and leaves it alone.
    """
    _inherit = 'retail.travel.allowance.request'

    payslip_id = fields.Many2one(
        'hr.payslip', readonly=True, copy=False, ondelete='set null',
        string="Paid In Payslip",
        help="The payslip that carried this allowance. Empty means it was paid outside payroll, "
             "or has not been paid at all.")

    def _unpay_blockers(self):
        """A payslip that carried this allowance IS a settlement, and this module is the only one
        that can see it. The travel module deliberately knows nothing about payroll, so the base
        check covers a payment reference and this adds the payslip on top."""
        blocker = super()._unpay_blockers()
        if blocker:
            return blocker
        if self.payslip_id:
            return self.env._(
                "This was paid through payslip %(slip)s, so it cannot be reversed here. Correct "
                "it on the payslip, where the money actually moved.",
                slip=self.payslip_id.number or self.payslip_id.display_name)
        return False
