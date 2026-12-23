"""One settled final settlement an employment rather than an employee (Change 6): somebody taken
back through an approved return and leaving again is settled again. The old index on the employee
alone goes; the new one, on the employee and the employment, is made by the upgrade itself."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("DROP INDEX IF EXISTS retail_final_settlement__one_settlement_per_employee")
