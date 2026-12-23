from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestBranchTreeVisibility(RetailHrCase):
    """A branch manager has to be able to open a department dropdown.

    Every branch is its own company and they all hang under one node, الفروع. That node was
    created without a company, so it took the installing user's: the group. A person allowed
    their own branch company and nothing else could read their department and not its parent --
    and hr.department.complete_name is computed up the tree, so Odoo's own _search_complete_name
    read the parent to build "الفروع / فرع المعادي" and refused.

    What reached the user was an error dialog saying they had stumbled upon top-secret records,
    on a dropdown listing their own branch. A branch manager reported it.
    """

    def _branch_of_its_own_company(self, name):
        company = self.env['res.company'].create({'name': name})
        department = self.env['hr.department'].create({
            'name': name,
            'parent_id': self.env.ref('ar_hr.branches_department').id,
            'company_id': company.id,
        })
        return department

    def _user_of(self, company, login):
        user = self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])],
        })
        # Written after creation: with ar_branch_management installed an HR officer is given
        # every branch when created, and this test needs one narrowed to a single company.
        user.write({'company_id': company.id, 'company_ids': [(6, 0, company.ids)]})
        return user

    def test_the_node_every_branch_hangs_under_belongs_to_no_company(self):
        """The fix itself. A grouping node shared by several companies belongs to none of them,
        and this is the property every assertion below rests on."""
        self.assertFalse(self.env.ref('ar_hr.branches_department').company_id)

    def test_a_branch_user_can_read_the_name_of_their_own_department(self):
        branch = self._branch_of_its_own_company("Visible Branch")
        user = self._user_of(branch.company_id, 'branch.reader')

        name = branch.with_user(user).with_context(
            allowed_company_ids=branch.company_id.ids).complete_name

        self.assertIn("Visible Branch", name)

    def test_a_branch_user_can_open_a_department_dropdown(self):
        """The exact call the web client makes for a many2one, which is where this surfaced:
        _search_complete_name reads complete_name on everything the search returned."""
        branch = self._branch_of_its_own_company("Searchable Branch")
        user = self._user_of(branch.company_id, 'branch.searcher')
        Department = self.env['hr.department'].with_user(user).with_context(
            allowed_company_ids=branch.company_id.ids)

        found = Department.name_search("Searchable")

        self.assertIn(branch.id, [row[0] for row in found])

    def test_the_dropdown_still_shows_that_user_only_their_own_branch(self):
        """The parent is shared; the branches are not. Reading the tree must not become seeing
        every company's departments in it."""
        mine = self._branch_of_its_own_company("My Branch")
        theirs = self._branch_of_its_own_company("Their Branch")
        user = self._user_of(mine.company_id, 'branch.scoped')
        Department = self.env['hr.department'].with_user(user).with_context(
            allowed_company_ids=mine.company_id.ids)

        visible = Department.search([('id', 'in', (mine + theirs).ids)])

        self.assertEqual(visible, mine)
