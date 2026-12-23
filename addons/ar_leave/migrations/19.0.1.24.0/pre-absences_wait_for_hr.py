"""Absences that waited for a branch to classify them wait for HR.

In SQL before the module loads, because the state they were in no longer exists.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""UPDATE retail_absence_review SET state = 'submitted'
                  WHERE state = 'to_classify'""")
    # What an HR decision on the day keeps to put back when it is undone.
    cr.execute("""UPDATE retail_absence_review
                  SET before_day_decision = jsonb_set(before_day_decision, '{state}', '"submitted"')
                  WHERE before_day_decision ->> 'state' = 'to_classify'""")
