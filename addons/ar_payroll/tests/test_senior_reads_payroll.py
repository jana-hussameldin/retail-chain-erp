"""the owner and the CCO opened the payslips and were refused the manual
adjustments on them. Senior management reads the figures -- payslips, their details, the payroll
summary -- and changes none of them."""
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestSeniorReadsPayroll(PayrollCase):

    def test_senior_management_opens_a_payslip_whole_and_changes_nothing(self):
        payslip = self._payslip(self._employee(wage=5200.0))
        for groups in ('base.group_user,ar_hr.group_executive_viewer',
                       'base.group_user,ar_hr.group_ceo'):
            with self.subTest(groups=groups):
                user = new_test_user(self.env, login='rc_senior_%s' % groups[-6:],
                                     groups=groups)
                slip = payslip.with_user(user)
                slip.read(list(slip.fields_get().keys()))
                slip.retail_adjustment_ids.read(['amount'])
                slip.line_ids.read(['name', 'total'])
                with self.assertRaises(AccessError):
                    self.env['retail.payslip.adjustment'].with_user(user).create({
                        'payslip_id': payslip.id, 'amount': 1.0, 'reason': 'x'})
