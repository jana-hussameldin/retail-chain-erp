"""How a terminal number is written out for a person to read.

One function rather than the same expression in three models, because the rule it encodes is not
the dash -- it is that a site with no letter yet produces NO label. An invented prefix would be
indistinguishable from a chosen one the moment somebody reads it off a screen, which is the same
reason the ten imported employees were left with blank national IDs rather than plausible fake
ones. Written once so that rule cannot drift between the punch, the enrolment and the employee.
"""


def format_device_label(branch_code, device_user_id):
    """"L" and "32" -> "L-32". No letter, or no number, -> False."""
    code = (branch_code or '').strip()
    number = (device_user_id or '').strip()
    return ('%s-%s' % (code, number)) if code and number else False
