import logging

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class RetailTravelRate(models.Model):
    """The figures HR approved, as data -- and every one of them is a FLOOR, not a fixed price.

    THE ONE RULE THAT SHAPES THIS WHOLE MODULE
    ------------------------------------------
    Confirmed by the user: "كل الحالات فيها استثناءات وقابلة للزيادة". Every amount in the travel
    policy is a minimum the company commits to, and the approver may go above it whenever the trip
    warrants -- a longer taxi ride, a hotel that costs more than three hundred, a transfer that has
    happened so often it deserves more.

    So the numbers here are not validated as equals and they are not caps. They are the answer to
    "what does the policy guarantee?", and the request records what was actually granted:

        granted < policy -> refused, naming the approved figure
        granted = policy -> the ordinary case, no explanation needed
        granted > policy -> allowed, and the reason is required and kept

    That last line is the whole point of storing them. An exception that leaves no trace is
    indistinguishable from a mistake six months later, and these figures are paid in cash.

    WHY effective_date
    ------------------
    Same reasoning as retail.shift.type, and for the same reason: a trip approved in March at
    the March meal rate must still reconcile against the March rate when somebody queries it in
    September. Raising the meal allowance is a NEW row with a later date, never an edit -- otherwise
    every settled claim silently starts disagreeing with the record that justified it.
    """
    _name = 'retail.travel.rate'
    _description = 'Travel Allowance Rate'
    _order = 'code, effective_date desc, id desc'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(
        required=True, index=True,
        help="Stable identifier the engine looks this rate up by. Two rows sharing a code are the "
             "same rate at different points in time.")

    value_type = fields.Selection(
        [('money', 'Amount of money'), ('factor', 'Multiplier')],
        required=True, default='money',
        help="Most rates are amounts. The governorate multiplier is not -- it multiplies the "
             "tariff rather than being added to it, so it is marked separately and never shown "
             "with a currency.")
    amount = fields.Float(
        required=True, digits=(16, 2),
        help="The minimum the policy guarantees. An approver may grant more, with a reason; "
             "nobody may grant less.")

    effective_date = fields.Date(
        required=True, default=fields.Date.context_today, index=True,
        help="First day this version of the rate applies. To change a figure, leave this row alone "
             "and add a new one with the same code and a later date.")
    active = fields.Boolean(default=True)
    note = fields.Text()

    _code_date_unique = models.Constraint(
        'unique (code, effective_date)',
        "This rate already has a version starting on that date.",
    )

    @api.constrains('amount')
    def _check_amount(self):
        for rate in self:
            if rate.amount < 0:
                raise ValidationError(_("A travel rate cannot be negative."))

    @api.depends('name', 'amount', 'value_type')
    def _compute_display_name(self):
        for rate in self:
            if rate.value_type == 'factor':
                rate.display_name = "%s (x%g)" % (rate.name or '', rate.amount)
            else:
                rate.display_name = "%s (%.2f)" % (rate.name or '', rate.amount)

    # The day HR actually approved the travel policy. The rates are seeded on this date rather
    # than on some safely-early one because it is the truth: before it, there was no approved
    # policy, and a request dated earlier genuinely has no figure to claim against.
    POLICY_APPROVED_ON = '2026-08-26'

    @api.model
    def _correct_seeded_effective_dates(self):
        """Put the seeded rates back on the date the policy was approved. Runs exactly once.

        WHY THIS GUARD IS A MARKER AND NOT "ONLY IF STILL AS SEEDED"
        -----------------------------------------------------------
        The usual guard in this project is to correct a seeded value only while it still holds
        exactly what we seeded, so that anything HR has since edited survives. That guard cannot
        be used here, because the thing being corrected IS an edit: every rate had its
        effective_date moved to from the interface, and the whole point of this
        function is to overwrite that. A value-based guard would skip precisely the rows it needs
        to touch.

        So it runs once behind a marker instead, the same shape as the overtime entitlement
        backfill. After that it never fires again, and a date HR sets deliberately afterwards is
        left alone.

        WHY IT MATTERED ENOUGH TO WRITE
        -------------------------------
        Moving an effective_date into the future does not leave the previous figure standing --
        it leaves NO figure in force. Every floor evaluated to zero, which meant a travel request
        could be submitted claiming nothing while every check on it passed. Raising a rate is
        meant to be a new row sharing the code; editing the date on the existing row silently
        switches the policy off until that date arrives.
        """
        marker = 'ar_travel.effective_dates_corrected'
        parameters = self.env['ir.config_parameter'].sudo()
        if parameters.get_param(marker):
            return 0

        approved = fields.Date.to_date(self.POLICY_APPROVED_ON)
        corrected = 0
        for xmlid in ('rate_branch_transfer', 'rate_branch_meal', 'rate_gov_meal_daily',
                      'rate_gov_overnight', 'rate_gov_transport', 'rate_gov_tariff_factor'):
            record = self.env.ref('ar_travel.%s' % xmlid, raise_if_not_found=False)
            if record and record.effective_date != approved:
                record.effective_date = approved
                corrected += 1

        parameters.set_param(marker, fields.Date.context_today(self).isoformat())
        if corrected:
            _logger.info(
                "retail travel: %s seeded rates moved back to the policy approval date %s",
                corrected, approved)
        return corrected

    @api.model
    def _correct_seeded_arabic_names(self):
        """Rename the seeded rates from السفر to الانتقالات on databases that already have them.

        WHY THIS NEEDS A FUNCTION AND NOT JUST A NEW ar.po
        --------------------------------------------------
        These rows carry noupdate="1", and Odoo honours that for translations too. The upgrade
        builds a jsonb concat whose operand order flips on the flag:

            noupdate IS NOT TRUE -> m.name || t.value (the .po wins)
            noupdate IS TRUE -> t.value || m.name (the stored value wins)

        That is deliberate and correct -- it is what stops an upgrade overwriting a name HR
        adjusted from the interface. It also means a rename we make later never reaches an
        installed database, which was measured rather than assumed: after `-u --i18n-overwrite`
        four of the six rates carried the new wording and these two still said أثناء السفر.

        So the correction comes through here, guarded the same way every other seed correction in
        this project is: it only touches a value that is still EXACTLY what we seeded. Anything HR
        has since edited is left alone.
        """
        corrections = {
            'rate_gov_meal_daily': (
                "بدل الوجبة اليومي أثناء السفر",
                "بدل الوجبة اليومي أثناء الانتقال"),
            'rate_gov_transport': (
                "بدل المواصلات أثناء السفر",
                "بدل المواصلات أثناء الانتقال"),
        }
        # Nothing to correct before Arabic is installed, and asking for it costs the whole
        # install: reading a field in a language the database does not have raises
        # "Invalid language code", and this runs from the data file, so a FRESH install of
        # ar_travel dies here. The seeded names are only ever written in Arabic by the .po
        # that a language install loads, so "no Arabic yet" and "nothing to correct" are the
        # same state.
        if not self.env['res.lang'].search_count([('code', '=', 'ar_001')]):
            return 0

        corrected = 0
        for xmlid, (seeded, renamed) in corrections.items():
            record = self.env.ref('ar_travel.%s' % xmlid, raise_if_not_found=False)
            if not record:
                continue
            arabic = record.with_context(lang='ar_001')
            if arabic.name == seeded:
                arabic.name = renamed
                corrected += 1
        return corrected

    @api.model
    def _in_force(self, code, on_date=None):
        """The version of `code` that applies on `on_date`. Empty recordset if HR has not set it."""
        on_date = on_date or fields.Date.context_today(self)
        return self.search([
            ('code', '=', code), ('effective_date', '<=', on_date),
        ], order='effective_date desc', limit=1)

    @api.model
    def _value(self, code, on_date=None, default=0.0):
        """The figure for `code`, or `default` when HR has not entered that rate yet.

        Returns the default rather than raising, because a missing rate must not stop somebody
        recording a trip that already happened. The request reports which figures came from a rate
        and which fell back, so an unconfigured policy is visible rather than silently assumed.
        """
        rate = self._in_force(code, on_date)
        return rate.amount if rate else default
