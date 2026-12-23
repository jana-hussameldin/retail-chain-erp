"""A shift given by mistake comes off before the approval: an × beside each
shift takes that one off, and «Cancel the shift» clears the person's week once it is confirmed."""
from odoo.tests import HttpCase, new_test_user, tagged

REMOVE = """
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
const row = (name) => [...document.querySelectorAll(".o_rc_se_row")]
.find((el) => el.querySelector(".o_rc_se_who").textContent.includes(name));
const shiftOf = (name) => row(name).querySelector(".o_rc_se_shift");
try {
const select = await until(() => one(".o_rc_se_select"), "the branches");
if (select.value !== "%(branch)s") { set(select, "%(branch)s"); }
await until(() => row("Remove Alice"), "the people");
// Two weeks on: its deadline is still ahead, so a change is a draft to approve.
for (const step of [1, 2]) {
one("button[title='Next week']").click();
await new Promise((resolve) => setTimeout(resolve, 800));
await until(() => row("Remove Alice") && !one(".o_rc_se_loading"), "week " + step);
}

set(shiftOf("Remove Alice"), "%(shift)s");
(await until(() => row("Remove Alice").querySelector(".o_rc_se_with_x .o_rc_se_x"), "the shift's ×")).click();
await until(() => shiftOf("Remove Alice").value === "" &&
!row("Remove Alice").querySelector(".o_rc_se_with_x .o_rc_se_x"), "the shift going");

set(shiftOf("Remove Alice"), "%(shift)s");
row("Remove Alice").querySelector(".o_rc_se_other").click();
const dayXs = () => row("Remove Alice").querySelectorAll(".o_rc_se_days .o_rc_se_x_sm");
const days = (await until(() => dayXs().length && dayXs(), "the days' ×")).length;
dayXs()[0].click();
await until(() => dayXs().length === days - 1, "one day going");
if (shiftOf("Remove Alice").value !== "%(shift)s") { throw new Error("the other days lost the shift"); }

set(shiftOf("Remove Bob"), "%(shift)s");
(await until(() => row("Remove Bob").querySelector(".o_rc_se_clear"), "Cancel the shift")).click();
const confirm = await until(() => one(".modal .modal-footer .btn-primary"), "the warning");
if (!one(".modal").textContent.includes("Remove Bob")) { throw new Error("the warning names nobody"); }
confirm.click();
await until(() => !one(".modal") && !row("Remove Bob").querySelector(".o_rc_se_clear")
&& shiftOf("Remove Bob").value === "", "the week clearing");
if (shiftOf("Remove Alice").value !== "%(shift)s") { throw new Error("clearing Bob touched Alice"); }
console.log("test successful");
} catch (error) {
console.error(error.message);
}
})();
"""


@tagged('post_install', '-at_install')
class TestShiftRemove(HttpCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create({'name': "Remove Branch", 'parent_id': root.id})
        hr = new_test_user(self.env, login='rc_remove_hr', groups='base.group_user,hr.group_hr_user')
        people = self.env['hr.employee'].create([
            {'name': name, 'department_id': self.branch.id, 'private_phone': '01012345678',
             'identification_id': '2990101800%04d' % number, 'hire_date': '2024-01-01'}
            for number, name in enumerate(("Remove Alice", "Remove Bob"), start=1)])
        hr.company_ids |= people.company_id
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Remove 08-16', 'code': 'REMOVE_EARLY', 'shift_family': 'morning',
            'hour_from': 8.0, 'hour_to': 16.0, 'effective_date': '2024-01-01'})

    def test_the_x_and_the_cancel_take_shifts_off_the_draft(self):
        script = REMOVE % {'branch': self.branch.id, 'shift': self.shift.id}
        self.browser_js('/odoo/action-ar_attendance.action_shift_entry', script,
            login='rc_remove_hr', ready="!!document.querySelector('.o_rc_se_head')")
