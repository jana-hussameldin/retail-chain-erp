"""The dashboard card for a scan the terminal sent under a code no employee is enrolled under.

Owner's report: "لوحة التحكم مبيجيبليش البصمات الغير معرفة" -- the dashboard never
had this card at all, though the same figure already existed, correctly, in the standalone
analytics app. Added once in the shared _retail_cards, so both apps show it.
"""
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestUnmatchedPunchCard(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Unmatched Branch", parent_id=root.id)
        self.other_branch = self._department("Unmatched Other Branch", parent_id=root.id)
        self.device = self._device(department=self.branch, serial_number='UNMATCHED0001')
        self.other_device = self._device(department=self.other_branch,
                                         serial_number='UNMATCHED0002')

    def _card(self, scope=None):
        # This test's own branches: a copy of production has today's real unknown scans too.
        scope = scope or [('department_id', 'in', [self.branch.id, self.other_branch.id])]
        cards = {c['key']: c for c in
                self.env['retail.attendance.today']._retail_cards(scope)}
        return cards['unmatched_punches_today']

    def test_an_unenrolled_scan_is_counted(self):
        self._punch(self.device, 'GHOST0001')

        card = self._card()

        self.assertEqual(card['value'], 1)

    def test_the_card_opens_exactly_the_punch_it_counted(self):
        punch = self._punch(self.device, 'GHOST0002')

        card = self._card()
        opened = self.env[card['model']].search(card['domain'])

        self.assertEqual(opened, punch)

    def test_a_matched_scan_is_not_counted(self):
        employee = self._employee(name="Enrolled Person", badge=False)
        self._enrol(self.device, 'KNOWN0001', employee)
        self._punch(self.device, 'KNOWN0001')

        card = self._card()

        self.assertEqual(card['value'], 0)

    def test_the_branch_scope_narrows_it_to_that_branch(self):
        self._punch(self.device, 'GHOST0003')
        self._punch(self.other_device, 'GHOST0004')

        card = self._card([('department_id', 'in', [self.branch.id])])

        self.assertEqual(card['value'], 1)
