"""One place that turns a moment into the clock the person reading it uses.

Every time this module printed an hour it wrote %H:%M, so a branch that reads 5 م on every other
screen in Odoo -- the punch list, the attendance records, the chatter -- was handed 17:00 by ours.
Two clocks in one workflow is a small thing until somebody is arguing about a deduction, and then
"17:00" is one more step between the reader and the argument.

The format is not chosen here. It is read from res.lang, which is where the rest of Odoo reads it,
so switching the company back to a 24-hour clock is a setting rather than a code change, and
nothing in this module can drift away from the rest of the screen.
"""
from datetime import datetime, time

from odoo.tools import format_time


def format_clock(env, value):
    """A wall-clock time, in the reader's own format. `value` must already be local."""
    if isinstance(value, datetime):
        value = value.time()
    return format_time(env, value, time_format='short')


def format_hour_float(env, hours):
    """The same, for a shift boundary, which Odoo stores as a float (9.5 is half past nine).

    Rounding the minutes can land on 60 -- 16.999 is a real value once a duration has been divided
    -- and datetime.time refuses it, so the carry is done here rather than crashing a label.
    """
    hours = hours % 24
    hour, minute = int(hours), int(round(hours % 1 * 60))
    if minute == 60:
        hour, minute = (hour + 1) % 24, 0
    return format_clock(env, time(hour, minute))


def hhmm(minutes):
    """A number of minutes as HR's attendance sheets write it: 00:49, 14:56."""
    return '%02d:%02d' % divmod(int(round(minutes or 0)), 60)
