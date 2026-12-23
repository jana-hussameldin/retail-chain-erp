"""One search for everything: Ctrl+K finds the people by
name or staff number, with the reader's own rights, and opens them."""
import json
from datetime import datetime, time
from zoneinfo import ZoneInfo

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

CAIRO, UTC = ZoneInfo('Africa/Cairo'), ZoneInfo('UTC')


def _titles(groups, key='employees'):
    return [row['title'] for group in groups if group['key'] == key for row in group['rows']]


@tagged('post_install', '-at_install')
class TestOneSearch(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Search = cls.env['retail.search']
        department = cls.env['hr.department'].create({'name': "Search Test Section"})
        cls.zeinab = cls.env['hr.employee'].create({
            'name': "زينب محمد الزيات", 'job_title': "كاشير", 'department_id': department.id})

    def test_a_name_is_found_by_its_words_in_any_order(self):
        self.assertIn(self.zeinab.name, _titles(self.Search.search_everything("الزيات زينب")))

    def test_and_by_the_staff_number(self):
        self.assertTrue(self.zeinab.employee_code)
        self.assertIn(self.zeinab.name, _titles(self.Search.search_everything(self.zeinab.employee_code)))

    def test_one_letter_finds_nothing(self):
        self.assertEqual(self.Search.search_everything("ز"), [])

    def test_the_line_says_the_job_and_the_first_punch_today(self):
        if 'hr.attendance' not in self.env:
            self.skipTest("no attendance app")
        today = fields.Date.context_today(self.Search)
        punched = datetime.combine(today, time(8, 58), CAIRO).astimezone(UTC).replace(tzinfo=None)
        if punched > fields.Datetime.now():
            self.skipTest("8:58 has not come yet today")
        self.env['hr.attendance'].create({'employee_id': self.zeinab.id, 'check_in': punched})
        row = next(r for g in self.Search.search_everything("زينب الزيات") for r in g['rows']
                   if r['title'] == self.zeinab.name)
        self.assertIn("كاشير", row['sub'])
        self.assertIn("8:58 ص", row['sub'])

    def test_somebody_without_the_files_finds_the_public_card(self):
        staff = new_test_user(self.env, login='rc_one_search_staff', groups='base.group_user')
        row = next(r for g in self.Search.with_user(staff).search_everything("زينب الزيات") for r in g['rows']
                   if r['title'] == self.zeinab.name)
        self.assertEqual(row['action']['res_model'], 'hr.employee.public')

    def test_senior_management_is_found_by_the_administrator_only(self):
        self.zeinab.sudo().retail_is_executive = True
        hr = new_test_user(self.env, login='rc_one_search_hr', groups='base.group_user,hr.group_hr_user')
        self.assertNotIn(self.zeinab.name, _titles(self.Search.with_user(hr).search_everything("زينب الزيات")))
        admin = new_test_user(self.env, login='rc_one_search_admin', groups='base.group_user,base.group_system')
        self.assertIn(self.zeinab.name, _titles(self.Search.with_user(admin).search_everything("زينب الزيات")))


@tagged('post_install', '-at_install')
class TestOneSearchScreen(HttpCase):

    def test_ctrl_k_finds_a_person_and_enter_opens_them(self):
        employee = self.env['hr.employee'].create({'name': "Ctrl K Searched Person"})
        code = """(async () => {
            const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
            async function until(what, condition, timeout = 20000) {
                const started = Date.now();
                for (;;) {
                    const value = condition();
                    if (value) return value;
                    if (Date.now() - started > timeout) throw new Error("timed out waiting for " + what);
                    await sleep(50);
                }
            }
            try {
                // The home screen first: an action that opens closes every dialog, the box with them.
                await until("the home screen", () => document.querySelector(".o_action_manager > *"));
                await sleep(500);
                // Pressed again until the box opens: the page may still be starting its services.
                const input = await until("the search box", () => {
                    const box = document.querySelector(".o_rc_search_input");
                    if (!box) {
                        document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true }));
                    }
                    return box;
                });
                input.value = %s;
                input.dispatchEvent(new Event("input", { bubbles: true }));
                await until("the person found", () => [...document.querySelectorAll(".o_rc_search_row b")]
                    .some((b) => b.textContent.includes("Ctrl K Searched Person")));
                input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
                await until("their file", () => document.querySelector(".o_form_view")
                    && document.querySelector(".o_form_view").textContent.includes("Ctrl K Searched Person"));
                console.log("test successful");
            } catch (error) {
                console.error(error.message);
            }
        })();""" % json.dumps("Searched Person Ctrl")
        self.browser_js('/odoo', code, login='admin', timeout=90)
        self.assertTrue(employee.exists())
