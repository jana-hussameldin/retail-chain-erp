"""The page behind the "no fingerprint number" card, and the absence cards' month.

One branch with one terminal. Two people work there, both in a section under the branch: one
already enrolled, one not. The terminal reports two numbers nobody owns: 47 (three scans) and
112 (one scan).
"""
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestUnlinkedFingerprints(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.Dashboard = self.env['retail.dashboard']
        location = self.env['hr.work.location'].create(
            {'name': "Unlinked Branch", 'address_id': self.env.company.partner_id.id})
        self.branch = self._department("Unlinked Branch", work_location_id=location.id,
                                       parent_id=self.env.ref('ar_hr.branches_department').id)
        self.section = self._department("Unlinked Cashiers", parent_id=self.branch.id)
        self.device = self._device(department=self.branch, name="Unlinked Door")
        self.job = self.env['hr.job'].create({'name': "Unlinked Cashier"})
        self.newcomer = self._employee("Unlinked Newcomer", department_id=self.section.id,
                                       job_id=self.job.id, badge=False)
        self.newcomer.sudo().hire_date = '2026-10-03'
        self.known = self._employee("Unlinked Known", department_id=self.section.id, badge=False)
        self._enrol(self.device, 'K1', self.known)
        for hour in (5, 6, 7):
            self._punch(self.device, '47', when='2026-10-0%s 0%s:00:00' % (hour, hour))
        self._punch(self.device, '112', when='2026-10-15 06:00:00')
        self.filters = {'branch_ids': [self.branch.id]}

    def _page(self, user=None):
        Dashboard = self.Dashboard.with_user(user) if user else self.Dashboard
        return Dashboard.fetch_unlinked_fingerprints(self.filters)

    def _card(self):
        return {card['key']: card for card in self.Dashboard.fetch_overview(
            self.filters)['cards']}['no_fingerprint']

    def test_the_card_opens_the_page_with_its_branch(self):
        card = self._card()
        self.assertEqual(card['value'], 1)
        self.assertEqual(card['action']['tag'], 'retail_unlinked_fingerprints')
        self.assertEqual(card['action']['params']['filters'], self.filters)

    def test_each_person_comes_with_branch_job_terminals_and_unknown_numbers(self):
        page = self._page()
        self.assertTrue(page['can_link'])
        self.assertEqual([row['id'] for row in page['employees']], [self.newcomer.id])
        row = page['employees'][0]
        self.assertEqual(row['job'], "Unlinked Cashier")
        self.assertEqual(row['branch_id'], self.branch.id)
        self.assertIn("Unlinked Cashiers", row['place'])
        self.assertTrue(row['hired'])
        self.assertTrue(row['days'])
        self.assertTrue(all(number['seen'] for number in row['numbers']))
        self.assertEqual([device['id'] for device in row['devices']], [self.device.id])
        self.assertEqual({number['code']: number['scans'] for number in row['numbers']},
                         {'47': 3, '112': 1})
        self.assertGreaterEqual(page['unknown_count'], 2)

    def test_linking_a_number_takes_the_person_off_the_page_and_the_card(self):
        before = self._page()['unknown_count']
        result = self.Dashboard.link_fingerprint(self.newcomer.id, self.device.id, ' 47 ')
        self.assertEqual(result['attached'], 3)
        enrolment = self.env['retail.device.enrolment'].search(
            [('device_id', '=', self.device.id), ('device_user_id', '=', '47')])
        self.assertEqual(enrolment.employee_id, self.newcomer)
        self.assertEqual(self.env['retail.attendance.punch'].search_count(
            [('device_id', '=', self.device.id), ('device_user_id', '=', '47'),
             ('employee_id', '=', self.newcomer.id)]), 3)
        page = self._page()
        self.assertFalse(page['employees'])
        self.assertEqual(page['unknown_count'], before - 1)
        self.assertEqual(self._card()['value'], 0)

    def test_a_typed_number_nobody_has_scanned_yet_links_too(self):
        result = self.Dashboard.link_fingerprint(self.newcomer.id, self.device.id, '300')
        self.assertEqual(result['attached'], 0)
        self.assertFalse(self._page()['employees'])

    def test_not_expected_to_scan_leaves_the_page(self):
        self.Dashboard.mark_no_fingerprint_expected(self.newcomer.id)
        self.assertTrue(self.newcomer.sudo().no_fingerprint_expected)
        self.assertFalse(self._page()['employees'])

    def test_only_hr_links(self):
        viewer = new_test_user(self.env, login='rc_unlinked_ops',
                               groups='base.group_user,ar_hr.group_operations_manager')
        page = self._page(viewer)
        self.assertFalse(page['can_link'])
        # Not HR's numbers to see, nor HR's hire date.
        for row in page['employees']:
            self.assertFalse(row['numbers'])
            self.assertFalse(row['hired'])
        with self.assertRaises(AccessError):
            self.Dashboard.with_user(viewer).link_fingerprint(
                self.newcomer.id, self.device.id, '47')
        with self.assertRaises(AccessError):
            self.Dashboard.with_user(viewer).mark_no_fingerprint_expected(self.newcomer.id)
        self.assertFalse(self.env['retail.device.enrolment'].search(
            [('device_id', '=', self.device.id), ('device_user_id', '=', '47')]))

    def test_absence_cards_count_the_chosen_month_only(self):
        for period in ('month', 'previous_month'):
            start, end = self.Dashboard._period_bounds({'period': period})[:2]
            cards = {card['key']: card for card in self.Dashboard.fetch_overview(
                {'period': period})['cards']}
            for key in ('absence_to_classify', 'absence_to_approve'):
                if key not in cards:
                    continue
                with self.subTest(period=period, card=key):
                    domain = cards[key]['domain']
                    self.assertIn(('date', '>=', start), domain)
                    self.assertIn(('date', '<=', end), domain)
                    self.assertEqual(cards[key]['value'], self.env[
                        'retail.absence.review'].search_count(domain))
                    self.assertTrue(cards[key]['range'])


# From the board's card to a linked number, in a real browser: the card opens the page, the
# person is there with the number their terminal reported, and linking takes them off it.
LINK_FROM_THE_PAGE = """
    const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    const $ = (selector, root = document) => root.querySelector(selector);
    async function until(what, condition, timeout = 20000) {
        const started = Date.now();
        for (;;) {
            const value = condition();
            if (value) {
                return value;
            }
            if (Date.now() - started > timeout) {
                throw new Error("timed out waiting for " + what);
            }
            await sleep(50);
        }
    }
    const person = () => [...document.querySelectorAll(".rc_unlinked_card")].find(
        (card) => card.textContent.includes("Unlinked Browser Person"));
    (async () => {
        try {
            const icon = await until("the card", () => $(".rc_dash .rc_kpi .fa-id-badge"));
            icon.closest(".rc_kpi").click();
            const card = await until("the person on the page", person);
            const number = [...card.querySelectorAll(".rc_unlinked_number")].find(
                (row) => $(".rc_unlinked_code", row).textContent.trim() === "UB47");
            if (!number) {
                throw new Error("the number their terminal reported is not offered");
            }
            number.click();
            await until("the link button", () => !$(".btn-primary", card).disabled);
            $(".btn-primary", card).click();
            await until("the person to leave the page", () => !person());
            console.log("test successful");
        } catch (error) {
            console.error(error.message);
        }
    })();
"""


@tagged('post_install', '-at_install')
class TestUnlinkedFingerprintsPage(HttpCase):

    def test_hr_links_a_number_from_the_page(self):
        location = self.env['hr.work.location'].create(
            {'name': "Browser Branch", 'address_id': self.env.company.partner_id.id})
        branch = self.env['hr.department'].create({
            'name': "Browser Branch", 'work_location_id': location.id,
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        device = self.env['retail.biometric.device'].create(
            {'name': "Browser Door", 'serial_number': 'UNLINKEDBROWSER1',
             'department_id': branch.id})
        person = self.env['hr.employee'].create({
            'name': "Unlinked Browser Person", 'department_id': branch.id,
            'private_phone': '01012345678', 'identification_id': '29801029900177'})
        self.env['retail.attendance.punch'].create({
            'device_id': device.id, 'device_user_id': 'UB47',
            'punch_time': '2026-10-05 06:00:00'})
        action = self.env.ref('retail_dashboard.action_retail_dashboard')
        self.browser_js('/odoo/action-%s' % action.id, LINK_FROM_THE_PAGE, login='admin')
        self.assertEqual(self.env['retail.device.enrolment'].search(
            [('device_id', '=', device.id), ('device_user_id', '=', 'UB47')]).employee_id, person)
