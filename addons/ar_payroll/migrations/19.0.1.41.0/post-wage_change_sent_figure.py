"""A wage change now keeps the figure the General Manager was sent, and his approval applies
that figure or nothing. A change already waiting was sent its current figure,
as far as anybody can tell now, so it starts on that: left at zero, every approval of one would be
refused as changed since it was sent."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE retail_wage_change
           SET gm_wage = new_wage
         WHERE gm_state = 'pending' AND gm_wage IS NULL
    """)
