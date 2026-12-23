from itertools import count

from odoo.tests import TransactionCase

VALID_NATIONAL_ID = '29801011234567'
VALID_PHONE = '01012345678'

# Generated IDs deliberately start '29801019', so they can never collide with VALID_NATIONAL_ID
# above -- tests that pin an exact value would otherwise fight the ones that just need any valid
# employee.
_NATIONAL_ID_SERIAL = count(1)


class RetailHrCase(TransactionCase):

    def _next_national_id(self):
        """A distinct, well-formed national ID per employee.

        The number has to be both 14 digits and unique across employees, so a single shared
        constant would fail the moment a test needed two employees at once.
        """
        return f'29801019{next(_NATIONAL_ID_SERIAL):06d}'

    def _create_employee(self, **values):
        """Create an employee that satisfies every mandatory rule unless a test overrides one."""
        # setdefault, not a plain value: a test passing identification_id=... or is_foreign_worker
        # is exercising exactly that rule and must keep control of it.
        if not values.get('is_foreign_worker'):
            values.setdefault('identification_id', self._next_national_id())
        employee = self.env['hr.employee'].create({
            'name': "Test Employee",
            'private_phone': VALID_PHONE,
            **values,
        })
        self.env.flush_all()
        return employee
