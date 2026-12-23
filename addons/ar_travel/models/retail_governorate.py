from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class RetailGovernorateTariff(models.Model):
    """The approved fare to each governorate. Shipped EMPTY, on purpose.

    The policy says the travel allowance is "تعريفة أقرب محافظة × 2 في اليوم" -- the nearest
    governorate's tariff, doubled, per day. That is a real table of real fares that only HR can
    supply, and it does not exist yet.

    So this model ships with no rows at all rather than with plausible-looking numbers. A seeded
    guess would be indistinguishable from an approved fare the moment somebody opens the screen,
    and it would be paid in cash to a real person. An empty table is visibly unfinished: the
    request form says so, refuses to compute a governorate travel allowance, and names the
    governorate that is missing.

    This is the same choice made for the national ID on the ten imported staff -- a blank that
    announces itself beats a fabricated value that passes every check.
    """
    _name = 'retail.governorate.tariff'
    _description = 'Governorate Travel Tariff'
    _order = 'name'

    name = fields.Char(
        required=True, translate=True,
        help="The governorate, as HR names it on the approved tariff sheet.")
    code = fields.Char(index=True, help="Optional short code, if HR uses one.")

    tariff = fields.Float(
        required=True, digits=(16, 2),
        help="The one-way fare HR approved for this governorate. The travel allowance is this "
             "figure multiplied by the policy factor (currently 2) for each day of the trip.")

    effective_date = fields.Date(
        required=True, default=fields.Date.context_today, index=True,
        help="First day this fare applies. Raise a fare by adding a new row with the same "
             "governorate and a later date, so trips already settled keep the fare they were "
             "calculated at.")
    # The governorate is on the sheet, the fare is not yet. Naming it after what is UNKNOWN rather
    # than after a workflow ("pending", "draft") follows the rule this project already applies to
    # rate_unknown and expected_hours_unknown: a zero that means "nobody has said yet" must be told
    # apart from a zero that means "nothing is owed", and the only thing that can tell them apart is
    # a flag beside the figure. Without it the choice was between an empty table -- where every
    # governorate but one refuses a journey and HR has nowhere to see what is missing -- and seeded
    # zeros, which would pay nothing for a real trip. This is the third answer: the list is complete
    # and visible, and every row on it still refuses to be claimed against until somebody approves a
    # fare.
    tariff_unknown = fields.Boolean(
        string="Awaiting HR tariff", default=False,
        help="The fare for this governorate has not been approved yet. The governorate can be "
             "picked on a request, but the request cannot be submitted until HR enters the fare "
             "and clears this.")

    active = fields.Boolean(default=True)
    note = fields.Text()

    _name_date_unique = models.Constraint(
        'unique (name, effective_date)',
        "This governorate already has a tariff starting on that date.",
    )

    @api.constrains('tariff', 'tariff_unknown')
    def _check_tariff(self):
        for record in self:
            if record.tariff_unknown:
                if record.tariff:
                    raise ValidationError(_(
                        "%(name)s is marked as awaiting an HR tariff, so it cannot carry a fare at "
                        "the same time. Either enter the approved fare and clear the mark, or "
                        "leave the fare at zero.", name=record.name))
                continue
            if record.tariff <= 0:
                raise ValidationError(_(
                    "A governorate tariff has to be more than zero. If the fare is genuinely not "
                    "known yet, mark the row as awaiting an HR tariff rather than entering nil -- "
                    "a zero fare on an ordinary row would quietly pay nothing for a real "
                    "journey."))

    @api.depends('name', 'tariff', 'tariff_unknown')
    def _compute_display_name(self):
        for record in self:
            if record.tariff_unknown:
                # "(0.00)" beside a governorate reads as a fare of nothing, which is the one
                # thing it must not read as.
                record.display_name = _("%(name)s (awaiting HR tariff)", name=record.name or '')
                continue
            record.display_name = "%s (%.2f)" % (record.name or '', record.tariff)

    @api.model
    def _in_force(self, governorate, on_date=None):
        """The fare for `governorate` on `on_date`, honouring effective dates."""
        if not governorate:
            return self.browse()
        on_date = on_date or fields.Date.context_today(self)
        return self.search([
            ('name', '=', governorate.name), ('effective_date', '<=', on_date),
        ], order='effective_date desc', limit=1)
