"""Zaki greets each reader, on the Smart Sales and HR pages, by the name set on their user, or Mr. and
their first name."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestZakiName(TransactionCase):

    def _name_for(self, user):
        return self.env['res.users'].with_user(user)._retail_zaki_name()

    def test_the_name_set_on_the_user_is_used_as_it_is(self):
        user = new_test_user(self.env, login='zaki.name.set', name="Omar Adel")
        user.retail_zaki_name = "  Omar "
        self.assertEqual(self._name_for(user), "Omar")

    def test_without_one_it_is_mr_and_the_first_name(self):
        user = new_test_user(self.env, login='zaki.name.default', name="Karim Samy")
        self.assertEqual(self._name_for(user), "Mr. Karim")
