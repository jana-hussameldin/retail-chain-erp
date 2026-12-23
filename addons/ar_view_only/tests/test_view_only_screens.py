"""The screens of a view-only user: nothing on them offers a change, they open
without an error, and every report prints."""
from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from ..models.showing import button_shows, method_shows

VIEW_ONLY = 'ar_view_only.group_view_only'
SCREENS = ('res.partner', 'hr.employee', 'hr.payslip', 'hr.payroll.structure', 'hr.salary.rule',
           'hr.leave', 'retail.travel.allowance.request')


@tagged('post_install', '-at_install')
class TestViewOnlyScreens(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.viewer = new_test_user(cls.env, login='viewer', groups=VIEW_ONLY)
        cls.plain = new_test_user(
            cls.env, login='plain', groups='base.group_user,base.group_partner_manager')

    def _arch(self, model, kind, user=None):
        Model = self.env[model].with_user(user or self.viewer)
        return etree.fromstring(Model.get_views([(False, kind)])['views'][kind]['arch'])

    def test_no_screen_offers_new_edit_or_delete(self):
        for model in SCREENS:
            if model not in self.env:
                continue
            for kind in ('list', 'form'):
                with self.subTest(model=model, kind=kind):
                    arch = self._arch(model, kind)
                    self.assertEqual([arch.get(key) for key in ('create', 'edit', 'delete')],
                                     ['False'] * 3)
                    self.assertFalse(arch.xpath("//field[not(@readonly='1')]"))

    def test_a_button_left_on_a_screen_only_shows_something(self):
        for model in SCREENS:
            if model not in self.env:
                continue
            for button in self._arch(model, 'form').iter('button'):
                if button.get('type') == 'object':
                    self.assertTrue(method_shows(button.get('name')), button.get('name'))

    def test_a_button_that_changes_or_exports_is_not_taken_for_one_that_shows(self):
        for name in ('action_view_payslips', 'action_print', 'action_preview',
                     'action_retail_print_statement', 'action_previous_month'):
            self.assertTrue(button_shows(name), name)
        for name in ('action_review', 'action_approve', 'action_open_refusal', 'action_payslip_done',
                     'action_export_xlsx', 'action_print_word', 'write',
                     'action_retail_publish_preview', 'name_create', False):
            self.assertFalse(button_shows(name), name)

    def test_odoo_is_told_it_may_only_read(self):
        Partner = self.env['res.partner'].with_user(self.viewer)
        self.assertTrue(Partner.has_access('read'))
        for operation in ('create', 'write', 'unlink'):
            self.assertFalse(Partner.has_access(operation))
            self.assertTrue(self.env['res.partner'].with_user(self.plain).has_access(operation))
            with self.assertRaises(AccessError):
                Partner.check_access(operation)

    def test_the_screens_of_everybody_else_are_untouched(self):
        self._arch('res.partner', 'form')
        arch = self._arch('res.partner', 'form', self.plain)
        self.assertIsNone(arch.get('edit'))
        self.assertTrue(arch.xpath("//field[not(@readonly='1')]"))

    def test_no_menu_opens_a_wizard_that_changes_something(self):
        Menu = self.env['ir.ui.menu']
        Action = self.env['ir.actions.actions']
        for menu in Menu.sudo().browse(Menu.with_user(self.viewer)._visible_menu_ids()):
            if menu.action and menu.action._name == 'ir.actions.act_window':
                self.assertTrue(Action._ar_view_only_shows(menu.action.id), menu.complete_name)


    def test_a_card_keeps_the_fields_it_reads(self):
        """A dropped button took its field with it, and the card that read it broke the screen."""
        arch = etree.fromstring('<kanban><templates><t t-name="card"><div t-if="record.city.value">'
                                '<a type="object" name="write"><field name="city"/></a></div></t>'
                                '</templates></kanban>')
        self.env['res.partner'].with_user(self.viewer)._ar_view_only_arch(arch)
        self.assertFalse(arch.xpath('//a'))
        self.assertEqual(arch.xpath('/kanban/field/@name'), ['city'])

    def test_only_a_menu_opens_through_a_server_action(self):
        action = self.env['ir.actions.server'].create({
            'name': 'Open partners', 'model_id': self.env.ref('base.model_res_partner').id,
            'state': 'code', 'code': "action = {'type': 'ir.actions.act_window_close'}"})
        mine = action.with_user(self.viewer)
        with self.assertRaises(AccessError):
            mine.run()
        self.env['ir.ui.menu'].create({
            'name': 'Open partners', 'action': 'ir.actions.server,%s' % action.id})
        self.assertTrue(mine.run())
        action.code = "env['res.partner'].create({'name': 'x'})"
        with self.assertRaises(AccessError):
            mine.run()


# Opens each menu as the web client does, and stops at the first error or at a New button.
OPEN_MENUS = """(async () => {
    const env = odoo.__WOWL_DEBUG__.root.env;
    const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    for (const menu of env.services.menu.getAll().filter((m) => %s.includes(m.xmlid))) {
        await env.services.action.doAction(menu.actionID, { clearBreadcrumbs: true });
        do { await pause(300); } while (document.querySelector(".o_loading_indicator"));
        const wrong = document.querySelector(
            ".o_error_dialog, .o_list_button_add, .o-kanban-button-new, .o_form_button_create");
        if (wrong) {
            console.error(menu.xmlid + ": " + wrong.innerText);
            return;
        }
    }
    console.log("test successful");
})()"""
MENUS = ['hr.menu_hr_department_kanban', 'hr.menu_hr_employee_user', 'payroll.payroll_menu_root',
         'hr_holidays.menu_hr_holidays_balance', 'ar_attendance.menu_attendance_punches',
         'ar_attendance.menu_month_map',
         'retail_insights.menu_daily_brief', 'retail_smart_sales.menu_smart_sales_merges']


@tagged('post_install', '-at_install')
class TestViewOnlyOpensAndPrints(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.viewer = new_test_user(
            cls.env, login='viewer4-only', password='viewer4-only', groups=VIEW_ONLY)

    def setUp(self):
        super().setUp()
        self.authenticate('viewer4-only', 'viewer4-only')

    def _call(self, model, method, *args):
        return self.make_jsonrpc_request(f'/web/dataset/call_kw/{model}/{method}', {
            'model': model, 'method': method, 'args': list(args), 'kwargs': {}})

    def test_the_web_client_is_told(self):
        self.assertTrue(self.make_jsonrpc_request('/web/session/get_session_info', {})['ar_view_only'])

    def test_the_dashboards_load(self):
        """What each board calls as it opens; a write among them would be refused, and raise."""
        for model, method, *args in (
                ('ir.http', 'lazy_session_info'),
                ('discuss.channel', 'channel_fetched', []),
                ('res.users.settings', 'retail_dashboard_preferences'),
                ('retail.dashboard', 'fetch_branches'),
                ('retail.dashboard', 'fetch_overview', {}),
                ('retail.task.board', 'fetch_tasks'),
                ('retail.activity.dashboard', 'get_overview', {'period': 'today'}),
                ('retail.shift.entry', 'retail_shift_entry'),
                ('retail.roster.board', 'retail_roster_board'),
                ('retail.attendance.month.map', 'retail_month_map'),
                ('retail.attendance.month.map', 'retail_month_person',
                 self.env['hr.employee'].create({'name': 'Read On The Map'}).id)):
            if model in self.env:
                with self.subTest(model=model, method=method):
                    self._call(model, method, *args)

    def test_menus_open_in_the_browser(self):
        self.browser_js('/odoo', OPEN_MENUS % MENUS, login='viewer4-only', ready=(
            '!!(odoo.__WOWL_DEBUG__ && odoo.__WOWL_DEBUG__.root'
            ' && odoo.__WOWL_DEBUG__.root.env.services.menu)'))

    def test_a_change_is_still_refused_before_it_runs(self):
        with self.assertRaises(Exception), mute_logger('odoo.http'):
            self._call('res.partner', 'message_post', self.viewer.partner_id.ids)

    def test_every_report_prints(self):
        wizards = [name for name, model in self.env.registry.items()
                   if model._transient and getattr(model, '_report_xmlid', None)]
        if 'retail.report.wizard' not in self.env:
            self.skipTest("The reports app is not installed here")
        self.assertGreater(len(wizards), 10)
        for name in sorted(wizards):
            with self.subTest(report=name), self.env.cr.savepoint():
                Wizard = self.env[name].with_user(self.viewer)
                # What the person types before printing (the bank letter's addressee and text).
                typed = {field.name: "Typed" for field in Wizard._fields.values()
                         if field.required and field.type in ('char', 'text', 'html')}
                wizard = Wizard.create({**typed, **Wizard.default_get(list(typed))})
                try:
                    action = wizard.action_print()
                except AccessError:
                    raise
                except UserError:
                    continue  # nothing to print in this database
                url = '/report/html/%s/%s' % (action['report_name'], wizard.id)
                # 422 is Odoo's answer to a message in words (the sales mirror is not set up here);
                # a refusal is 403.
                self.assertIn(self.url_open(url, timeout=120).status_code, (200, 422))
