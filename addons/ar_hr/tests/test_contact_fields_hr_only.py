"""House rule 10: outside HR a colleague is a name, a job, a department and a
face. No work email, no phone, no work address -- and Odoo's own screens keep working for the
people who no longer see them.
"""
from lxml import etree

from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.tools.safe_eval import safe_eval

from .common import RetailHrCase

CONTACT = ('work_email', 'work_phone', 'mobile_phone')
PUBLIC_HIDDEN = CONTACT + ('address_id', 'work_location_id')
# What Odoo's own avatar card asks for: resource_mail's list plus hr's additions to it.
AVATAR_CARD = ['email', 'im_status', 'name', 'phone', 'share', 'user_id', 'department_id',
               'hr_icon_display', 'job_title', 'show_hr_icon_display', 'work_email',
               'work_location_id', 'work_phone']


@tagged('post_install', '-at_install')
class TestContactFieldsAreHrOnly(RetailHrCase):

    def setUp(self):
        super().setUp()
        department = self.env['hr.department'].create({'name': "Contact Branch"})
        lead_employee = self._create_employee(name="Contact Lead", department_id=department.id)
        self.colleague = self._create_employee(
            name="Contact Colleague", department_id=department.id, parent_id=lead_employee.id)
        self.colleague.write({'work_email': 'colleague@retail.test',
                              'work_phone': '0223456789', 'mobile_phone': '01098765432'})
        own_employee = self._create_employee(name="Contact Self", department_id=department.id)

        self.lead = new_test_user(
            self.env, login='rc_contact_lead', groups='base.group_user,ar_hr.group_team_leader')
        lead_employee.user_id = self.lead
        self.plain = new_test_user(self.env, login='rc_contact_plain', groups='base.group_user')
        own_employee.user_id = self.plain
        own_employee.write({'work_email': 'self@retail.test', 'work_phone': '0221112222',
                            'mobile_phone': '01011112222'})
        self.own_employee = own_employee
        self.officer = new_test_user(
            self.env, login='rc_contact_officer', groups='base.group_user,hr.group_hr_user')

        self.outside_hr = [self.lead, self.plain]
        if self.env.ref('ar_payroll.group_branch_accountant', raise_if_not_found=False):
            self.outside_hr.append(new_test_user(
                self.env, login='rc_contact_accountant',
                groups='base.group_user,ar_payroll.group_branch_accountant'))
        self.supervisors = [self.lead]

    def test_the_public_profile_shows_no_contact_outside_hr(self):
        for user in self.outside_hr:
            public = self.env['hr.employee.public'].with_user(user).browse(self.colleague.id)
            values = public.read(['name', 'job_title', 'department_id'])[0]
            self.assertEqual(values['name'], "Contact Colleague", user.login)
            for name in PUBLIC_HIDDEN:
                with self.assertRaises(AccessError, msg="%s read %s" % (user.login, name)):
                    public.read([name])
            rows = public.search_read([('id', '=', self.colleague.id)])
            self.assertFalse(set(rows[0]) & set(PUBLIC_HIDDEN), user.login)

    def test_a_supervisor_reads_no_contact_on_the_employee_either(self):
        for user in self.supervisors:
            employee = self.colleague.with_user(user)
            self.assertEqual(employee.read(['name'])[0]['name'], "Contact Colleague")
            for name in CONTACT:
                with self.assertRaises(AccessError, msg="%s read %s" % (user.login, name)):
                    employee.read([name])

    def test_hr_reads_every_contact(self):
        values = self.colleague.with_user(self.officer).read(list(CONTACT))[0]
        self.assertEqual(values['work_email'], 'colleague@retail.test')
        self.assertEqual(values['mobile_phone'], '01098765432')

    def test_everybody_still_reads_their_own_through_my_profile(self):
        values = self.plain.with_user(self.plain).read(list(CONTACT))[0]
        self.assertEqual(values['work_email'], 'self@retail.test')
        self.assertEqual(values['work_phone'], '0221112222')
        self.assertEqual(values['mobile_phone'], '01011112222')

    def test_the_avatar_card_opens_without_the_contact_lines(self):
        """One field the reader may not read refused the whole card. Outside HR the card reads
        the public profile; a screen can still point it at hr.employee, which the Finance Manager
        reads without its contact fields."""
        for user in self.outside_hr:
            public = self.env['hr.employee.public'].with_user(user).browse(self.colleague.id)
            card = public.get_avatar_card_data(AVATAR_CARD)[0]
            self.assertEqual(card['name'], "Contact Colleague", user.login)
            self.assertFalse(set(card) & set(PUBLIC_HIDDEN), user.login)
        finance = new_test_user(self.env, login='rc_contact_finance',
                                groups='base.group_user,ar_hr.group_finance_manager')
        card = self.colleague.with_user(finance).get_avatar_card_data(AVATAR_CARD)[0]
        self.assertEqual(card['name'], "Contact Colleague")
        self.assertFalse(set(card) & set(CONTACT))

    def _search_box(self, model, user, text):
        """Run what typing `text` into the default search box runs."""
        Model = self.env[model].with_user(user)
        arch = etree.fromstring(Model.get_views([(False, 'search')])['views']['search']['arch'])
        node = arch.xpath("//field[@name='name']")[0]
        return Model.search(safe_eval(node.get('filter_domain'), {'self': text}))

    def test_the_search_box_works_outside_hr(self):
        """The default filter named the work email and the badge, and a filter naming a field the
        reader may not read refuses the whole search."""
        for user in self.outside_hr:
            self.assertIn(self.colleague.id, self._search_box(
                'hr.employee.public', user, "Contact Colleague").ids, user.login)
        for user in self.supervisors:
            self.assertIn(self.colleague, self._search_box(
                'hr.employee', user, "Contact Colleague"), user.login)
        self.assertIn(self.colleague, self._search_box(
            'hr.employee', self.officer, "Contact Colleague"))

    def test_the_boards_do_not_test_a_field_the_reader_never_loaded(self):
        """Odoo drops a field the reader may not read and keeps the card line that tests it, and
        record.work_email on a record that never loaded it stops the whole board rendering."""
        for user in self.outside_hr:
            arch = self.env['hr.employee.public'].with_user(user).get_views(
                [(False, 'kanban')])['views']['kanban']['arch']
            self.assertNotIn('record.work_email', arch, user.login)
            self.assertNotIn('record.work_phone', arch, user.login)
        for user in self.supervisors:
            arch = self.env['hr.employee'].with_user(user).get_views(
                [(False, 'kanban')])['views']['kanban']['arch']
            self.assertNotIn('record.work_email', arch, user.login)
        arch = self.env['hr.employee'].with_user(self.officer).get_views(
            [(False, 'kanban')])['views']['kanban']['arch']
        self.assertIn('record.work_email', arch, "HR keeps the line")

    def test_the_task_board_still_answers_outside_hr(self):
        for user in self.outside_hr:
            self.env['retail.task.board'].with_user(user).fetch_tasks()
