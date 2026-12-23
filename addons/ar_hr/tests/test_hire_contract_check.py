"""The employee file says when the hire date and the first contract disagree.

Hired on the 8th, first contract from the 18th: paid from the 18th, three days instead of
thirteen, and nobody saw why until the salary sheet came out.
"""
from datetime import date

from odoo.tests import tagged

from .common import RetailHrCase


@tagged('post_install', '-at_install')
class TestHireContractCheck(RetailHrCase):

    def test_the_file_says_when_hire_and_contract_disagree(self):
        employee = self._create_employee(hire_date=date(2026, 11, 8))
        employee.version_id.sudo().contract_date_start = date(2026, 11, 18)

        self.assertIn("first contract starts", employee.retail_hire_contract_mismatch)

        employee.version_id.sudo().contract_date_start = date(2026, 11, 8)
        self.assertFalse(employee.retail_hire_contract_mismatch)
