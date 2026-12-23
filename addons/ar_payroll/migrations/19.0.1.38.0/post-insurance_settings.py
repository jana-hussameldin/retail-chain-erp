"""The insurance bounds were one pair of system parameters per year (ar_payroll.insurance_wage_min_
<year> / _max_<year>); they are now one set of figures HR keeps. The latest
pair set on this database for a year from 2026 to this one becomes the settings (an older one is
below the 2026 defaults the settings start on, a later one is not in force yet), and the per-year
keys up to this year go, so nobody edits a key nothing reads any more. A later year's are kept and
logged: HR set them ahead, and enters them in the settings when that year begins."""
import logging
import re

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)

YEARLY = re.compile(r'^ar_payroll\.insurance_wage_(min|max)_(\d{4})$')
DEFAULTS_YEAR = 2026     # the year INSURANCE_DEFAULTS are the bounds of


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Parameter = env['ir.config_parameter']
    this_year = fields.Date.context_today(Parameter).year
    yearly = Parameter.search([('key', '=like', 'ar_payroll.insurance_wage_%')]).filtered(
        lambda p: YEARLY.match(p.key))
    pairs = {}
    for parameter in yearly:
        side, year = YEARLY.match(parameter.key).groups()
        pairs.setdefault(int(year), {})[side] = parameter.value
    complete = [year for year, pair in pairs.items()
                if DEFAULTS_YEAR <= year <= this_year and pair.get('min') and pair.get('max')]
    if complete and not Parameter.get_param('ar_payroll.insurance_wage_min'):
        latest = max(complete)
        Parameter.set_param('ar_payroll.insurance_wage_min', pairs[latest]['min'])
        Parameter.set_param('ar_payroll.insurance_wage_max', pairs[latest]['max'])
        _logger.info("Insurance settings taken from %s's bounds: %s to %s",
                     latest, pairs[latest]['min'], pairs[latest]['max'])
    # A pair HR set ahead for a year not begun is not lost: kept, and said, for HR to enter in the
    # settings when that year begins.
    ahead = yearly.filtered(lambda p: int(YEARLY.match(p.key).group(2)) > this_year)
    if ahead:
        _logger.warning("Insurance bounds set ahead for a later year, kept for HR to enter in the "
                        "settings when it begins: %s",
                        ', '.join('%s=%s' % (p.key, p.value) for p in ahead))
    gone = yearly - ahead
    if gone:
        _logger.info("Per-year insurance keys removed: %s", ', '.join(gone.mapped('key')))
        gone.unlink()
