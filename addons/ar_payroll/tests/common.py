def six_day_calendar(env):
    """The branch working week, Saturday to Thursday, nine hours a day. The payslip counts a 30-day
    month whatever the schedule, but overtime and attendance still read it, so a test that does not
    fix the schedule is at the mercy of whatever the company's default calendar happens to be."""
    return env['resource.calendar'].create({
        'name': "Six-Day Branch Week (test)",
        'attendance_ids': [(5, 0, 0)] + [
            (0, 0, {'name': "Day %s" % dow, 'dayofweek': str(dow),
                    'hour_from': 9.0, 'hour_to': 18.0})
            for dow in (5, 6, 0, 1, 2, 3)],
    })
