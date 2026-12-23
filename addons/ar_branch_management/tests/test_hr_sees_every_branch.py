"""What is ticked in the company switcher is what everybody reads, HR included.

From an HR officer read every branch's days and punches whatever was ticked; the map
then listed a branch left unticked, and its day failed to open on the employee, whom Odoo's own
rule reads through the ticked companies. HR opens with every branch ticked, so nothing is lost
by default; a branch ticked off is a branch filtered out, on every screen alike.
"""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

DAY = '2025-01-25'


@tagged('post_install', '-at_install')
class TestHrSeesEveryBranch(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        self.branch_a = Department.create({'name': "Seen Branch A", 'parent_id': root.id})
        self.branch_b = Department.create({'name': "Seen Branch B", 'parent_id': root.id})
        (self.branch_a | self.branch_b).action_create_branch_company()
        self.company_a = self.branch_a.branch_company_id
        self.company_b = self.branch_b.branch_company_id
        self.person_b = self.env['hr.employee'].create({
            'name': "Seen Person B", 'department_id': self.branch_b.id,
            'company_id': self.company_b.id, 'private_phone': '01012345678'})
        self.day_b = self.env['retail.attendance.day'].create({
            'employee_id': self.person_b.id, 'department_id': self.branch_b.id, 'date': DAY,
            'state': 'warning'})
        device = self.env['retail.biometric.device'].create({
            'name': "Seen Terminal B", 'serial_number': 'SEENB931',
            'department_id': self.branch_b.id})
        self.punch_b = self.env['retail.attendance.punch'].create({
            'device_id': device.id, 'device_user_id': '931',
            'punch_time': '2025-01-25 06:05:00'})

    def _ticked(self, user, model, companies):
        return self.env[model].with_user(user).with_context(allowed_company_ids=companies.ids)

    def _hr(self, login='rc_seen_hr'):
        officer = new_test_user(self.env, login=login,
                                groups='base.group_user,hr.group_hr_user')
        self.assertIn(self.company_b, officer.company_ids, "HR is allowed every branch")
        return officer

    def test_hr_reads_a_branch_while_it_is_ticked_and_not_once_it_is_not(self):
        officer = self._hr()
        both = officer.company_id | self.company_a | self.company_b
        without_b = officer.company_id | self.company_a

        for model, record in (('retail.attendance.day', self.day_b),
                              ('retail.attendance.punch', self.punch_b)):
            self.assertEqual(self._ticked(officer, model, both).search(
                [('id', '=', record.id)]), record, model)
            self.assertFalse(self._ticked(officer, model, without_b).search(
                [('id', '=', record.id)]), model)

    def test_the_month_map_lists_only_ticked_branches_and_every_day_it_lists_opens(self):
        officer = self._hr()
        Map = self._ticked(officer, 'retail.attendance.month.map',
                           officer.company_id | self.company_a)
        board = Map.retail_month_map(False, DAY)
        self.assertNotIn(self.branch_b.id, [branch['id'] for branch in board['branches']])

        ticked = officer.company_id | self.company_a | self.company_b
        board = self._ticked(officer, 'retail.attendance.month.map', ticked) \
            .retail_month_map(self.branch_b.id, DAY)
        self.assertEqual(board['department_id'], self.branch_b.id)
        ids = [cell['id'] for row in board['rows'] for cell in row['cells'] if cell['id']]
        self.assertIn(self.day_b.id, ids)
        days = self._ticked(officer, 'retail.attendance.day', ticked).browse(ids)
        self.assertTrue(days.read(['display_name', 'employee_id', 'state']))

    def test_a_day_of_somebody_moved_to_a_branch_left_unticked_still_opens(self):
        """The day stays filed under the branch it was worked in; its person has since moved to
        a branch that is not ticked. The day is listed, so it has to open."""
        officer = self._hr('rc_seen_hr_moved')
        self.person_b.sudo().company_id = self.company_a
        ticked = officer.company_id | self.company_b
        Day = self._ticked(officer, 'retail.attendance.day', ticked)
        day = Day.search([('id', '=', self.day_b.id)])
        self.assertEqual(day, self.day_b)
        form = Day.get_view(view_type='form')
        fields = [name for name in Day.fields_get() if name in form['arch']]
        day.read(fields)
        self.assertIn("Seen Person B", day.display_name)

    def test_the_records_naming_a_person_follow_the_switcher_too(self):
        """Permissions, errands, absence reviews and the payroll's records go
        with the person's company."""
        officer = self._hr('rc_seen_hr_change')
        permission = self.env['retail.attendance.permission'].create({
            'employee_id': self.person_b.id, 'date': DAY, 'kind': 'late', 'reason': "Doctor"})
        both = officer.company_id | self.company_a | self.company_b
        without_b = officer.company_id | self.company_a
        mine = [('id', '=', permission.id)]
        self.assertEqual(self._ticked(officer, permission._name, both).search(mine), permission)
        self.assertFalse(self._ticked(officer, permission._name, without_b).search(mine))
        for model in ('retail.attendance.permission', 'retail.attendance.mission',
                      'retail.overtime.exception',
                      'retail.overtime.month', 'retail.absence.review',
                      'retail.salary.charge', 'retail.violation',
                      'retail.deduction.waiver'):
            if model not in self.env:
                continue
            rules =self.env['ir.rule'].sudo().search([
                ('model_id.model', '=', model), ('global', '=', True),
                ('domain_force', 'ilike', 'employee_id.company_id')])
            self.assertTrue(rules, model)

    def test_the_general_manager_reads_what_is_ticked(self):
        gm = new_test_user(self.env, login='rc_seen_gm', groups='base.group_user,ar_hr.group_ceo')
        self.assertIn(self.company_b, gm.company_ids)
        without_b = gm.company_id | self.company_a

        days = self._ticked(gm, 'retail.attendance.day', without_b).search(
            [('id', '=', self.day_b.id)])
        board = self._ticked(gm, 'retail.attendance.month.map', without_b) \
            .retail_month_map(False, DAY)

        self.assertFalse(days)
        self.assertNotIn(self.branch_b.id, [branch['id'] for branch in board['branches']])

    def test_a_team_leader_reads_one_branch_alone(self):
        manager = new_test_user(self.env, login='rc_seen_manager',
                                groups='base.group_user,ar_hr.group_team_leader')
        self.branch_a.manager_id = self.env['hr.employee'].create({
            'name': "Seen Manager A", 'department_id': self.branch_a.id,
            'company_id': self.company_a.id, 'user_id': manager.id})
        manager.write({'company_ids': [(6, 0, (self.company_a | self.company_b).ids)],
                       'company_id': self.company_a.id})

        days = self._ticked(manager, 'retail.attendance.day', self.company_a).search(
            [('id', '=', self.day_b.id)])
        self.assertFalse(days)
        self.assertEqual(manager._retail_branch_rule_companies(self.company_a.ids),
                         self.company_a.ids)
        officer = self._hr('rc_seen_hr_beside_manager')
        self.assertEqual(officer._retail_branch_rule_companies(self.company_a.ids),
                         self.company_a.ids)

    def test_a_record_of_an_unticked_branch_names_its_branch_so_the_screen_opens_it(self):
        """HR opened an absence from the month close's list with its branch unticked and met
        «خطأ في الوصول». The refusal names the branch to tick, which is what lets
        Odoo's form tick it and open the record."""
        officer = self._hr('rc_seen_hr_suggest')
        permission = self.env['retail.attendance.permission'].create({
            'employee_id': self.person_b.id, 'date': DAY, 'kind': 'late', 'reason': "Doctor"})
        unticked = self._ticked(officer, 'retail.attendance.permission',
                                officer.company_id | self.company_a)
        with self.assertRaises(AccessError) as refused:
            unticked.browse(permission.id).read(['employee_id'])
        suggested = getattr(refused.exception, 'context', {}).get('suggested_company')
        self.assertEqual(suggested and suggested['id'], self.company_b.id)
