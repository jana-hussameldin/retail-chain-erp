"""A view that has fallen behind its model, reproduced and repaired.

Production had hr_employee_public without leave_manager_id, and the org chart failed for every
user outside HR. The test builds that state on purpose -- the view recreated with one column
fewer -- and checks both halves: that a plain employee's read fails exactly as it did, and that
the repair makes it work again. The DDL runs inside the test transaction and is rolled back with
it, like the rest of the test.
"""
from psycopg2.errors import UndefinedColumn

from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestSqlViewSync(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Sync = self.env['retail.sql.view.sync']
        self.employee = self.env['hr.employee'].create({'name': "View Sync Employee"})
        self.user = new_test_user(self.env, login='rc_view_sync_plain', groups='base.group_user')

    def _drop_column_from_view(self, column):
        """Recreate hr_employee_public exactly as it is, minus one column."""
        cr = self.env.cr
        cr.execute("SELECT column_name FROM information_schema.columns "
                   "WHERE table_name = 'hr_employee_public' ORDER BY ordinal_position")
        keep = [name for name, in cr.fetchall() if name != column]
        cr.execute("ALTER VIEW hr_employee_public RENAME TO hr_employee_public_full")
        cr.execute("CREATE VIEW hr_employee_public AS SELECT %s FROM hr_employee_public_full"
                   % ', '.join('"%s"' % name for name in keep))

    def _read_as_plain_employee(self):
        """The way the org chart reads: attribute access, which fetches every prefetched column
        at once. read(['name']) would ask for that one column and never touch the missing one."""
        self.env.invalidate_all()
        public = self.env['hr.employee.public'].with_user(self.user).browse(self.employee.id)
        return public.name

    def test_a_complete_database_has_no_stale_view(self):
        self.assertEqual(self.Sync._stale_views(), {})

    def test_a_view_missing_a_column_breaks_reads_and_the_repair_restores_them(self):
        # employee_code rather than leave_manager_id: it is this module's own field, so the test
        # does not depend on hr_holidays being installed to reproduce the same failure.
        self._drop_column_from_view('employee_code')

        self.assertEqual(self.Sync._stale_views(), {'hr.employee.public': ['employee_code']})
        with self.assertRaises(UndefinedColumn), mute_logger('odoo.sql_db'), \
                self.env.cr.savepoint():
            self._read_as_plain_employee()

        repaired = self.Sync._repair_stale_views()

        self.assertEqual(repaired, {'hr.employee.public': ['employee_code']})
        self.assertEqual(self.Sync._stale_views(), {})
        self.assertEqual(self._read_as_plain_employee(), "View Sync Employee")

    def test_nothing_is_rebuilt_when_nothing_is_stale(self):
        self.assertEqual(self.Sync._repair_stale_views(), {})
