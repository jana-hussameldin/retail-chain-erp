"""«Pick their shift» opens a picker that gives the shift: the press used to
filter a list further down the page, and looked as if it did nothing."""
from odoo.tests import HttpCase, new_test_user, tagged

PICK = """
(async () => {
const until = async (find, what) => {
const started = Date.now();
while (!find()) {
if (Date.now() - started > 20000) { throw new Error("never came: " + what); }
await new Promise((resolve) => setTimeout(resolve, 100));
}
return find();
};
const set = (el, value) => {
el.value = value;
el.dispatchEvent(new Event("change", { bubbles: true }));
};
const one = (selector) => document.querySelector(selector);
try {
const branch = %(branch)s;
const select = await until(() => one(".o_rc_se_select"), "the branches");
if (select.value !== String(branch)) { set(select, String(branch)); }
const listed = () => one(".o_rc_se_list")?.textContent.includes("Picker Alice");
await until(() => listed() && one(".o_rc_se_look_open"), "the people beside the cases");
if (!one(".o_rc_se_cases")) { one(".o_rc_se_look_toggle").click(); }
(await until(() => one(".o_rc_se_case .btn-light"), "the button")).click();
await until(() => one(".o_rc_sp"), "the picker");
const ticked = document.querySelectorAll(".o_rc_sp_people input:checked").length;
if (ticked !== 1) { throw new Error(`${ticked} ticked, expected the one pressed`); }
one(".o_rc_sp_all input").click();
set(one(".o_rc_sp_shift"), "%(shift)s");
document.querySelectorAll(".o_rc_sp_day")[6].click();
(await until(() => one(".o_rc_sp_save:not([disabled])"), "save")).click();
await until(() => !one(".o_rc_sp"), "the picker closing");
await until(() => !one(".o_rc_se_case:not(.o_rc_se_case_done) .fa-user-plus"),
"the cases going");
console.log("test successful");
} catch (error) {
console.error(error.message);
}
})();
"""

GRID = """
(async () => {
const started = Date.now();
while (!document.querySelector(".o_rc_roster_locked")) {
if (Date.now() - started > 20000) { console.error("no week ever closed"); return; }
document.querySelector(".o_rc_roster_nav .btn").click();
await new Promise((resolve) => setTimeout(resolve, 500));
}
if (!document.querySelector(".o_rc_roster_grid")) { console.error("a closed week hides its people"); return; }
console.log("test successful");
})();
"""


@tagged('post_install', '-at_install')
class TestShiftPicker(HttpCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch, _other = self.env['hr.department'].create([
            {'name': "Picker Branch", 'parent_id': root.id},
            {'name': "Picker Other Branch", 'parent_id': root.id}])
        hr = new_test_user(self.env, login='rc_picker_hr', groups='base.group_user,hr.group_hr_user')
        self.people = self.env['hr.employee'].create([
            {'name': name, 'department_id': self.branch.id, 'private_phone': '01012345678',
             'identification_id': '2990101900%04d' % number, 'hire_date': '2024-01-01'}
            for number, name in enumerate(("Picker Alice", "Picker Bob"), start=1)])
        hr.company_ids |= self.people.company_id

    def test_the_press_gives_everybody_the_shift_and_the_day_off(self):
        shift = self.env['retail.shift.type'].create({
            'name': 'Picker 08-16', 'code': 'PICKER_EARLY', 'shift_family': 'morning',
            'hour_from': 8.0, 'hour_to': 16.0, 'effective_date': '2024-01-01'})

        script = PICK % {'branch': self.branch.id, 'shift': shift.id}
        self.browser_js('/odoo/action-ar_attendance.action_shift_entry', script,
            login='rc_picker_hr', ready="!!document.querySelector('.o_rc_se_head')")

        week = self.env['retail.roster.week'].search([('department_id', '=', self.branch.id)])
        rows = self.env['retail.shift.roster'].search([('employee_id', 'in', self.people.ids)])
        for person in self.people:
            own = rows.filtered(lambda row, person=person: row.employee_id == person)
            days = [(row.shift_type_id.id, row.is_rest) for row in own.sorted('date')] or \
                [(day[0], day[1]) for day in week.plan[str(person.id)]]
            self.assertEqual(days, [(shift.id, False)] * 6 + [(False, True)], person.name)

    def test_a_closed_week_still_shows_its_people(self):
        self.browser_js('/odoo/action-ar_attendance.action_roster_board', GRID,
            login='rc_picker_hr', ready="!!document.querySelector('.o_rc_roster_head')")
