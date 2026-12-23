"""An access error says what was refused and what to do, without ids or technical names
."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestFriendlyErrors(TransactionCase):

    def setUp(self):
        super().setUp()
        self.user = self.env['res.users'].create({
            'name': "Plain Clerk", 'login': "plain.clerk.errors",
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})

    def test_a_refused_model_is_named_in_words(self):
        with self.assertRaises(AccessError) as caught:
            self.env['res.groups'].with_user(self.user).create({'name': "Nope"})
        message = str(caught.exception)
        self.assertNotIn("res.groups", message)
        self.assertNotIn("id=", message)
        self.assertIn("administrator", message)

    def test_a_hidden_field_names_no_field_and_no_model(self):
        """a branch read "Version" and "(hr.employee)" in the dialog. The kind
        of record says what was refused; the internal names say nothing to it."""
        employee = self.env['hr.employee'].create({'name': "Hidden Field Person",
                                                   'identification_id': '29901019444001'})
        with self.assertRaises(AccessError) as caught:
            employee.with_user(self.user).read(['identification_id'])
        message = str(caught.exception)
        for technical in ("hr.employee", "hr.version", "identification_id", "Version",
                          "Implicitly"):
            self.assertNotIn(technical, message, technical)
