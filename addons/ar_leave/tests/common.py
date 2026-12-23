from itertools import count

from odoo.tests import TransactionCase

from odoo.addons.ar_attendance.tests.common import TerminalsDeliver

_NATIONAL_ID_SERIAL = count(1)


class RetailLeaveCase(TerminalsDeliver, TransactionCase):

    def _next_national_id(self):
        return f'29801019{next(_NATIONAL_ID_SERIAL):06d}'

    def _employee(self, name, **values):
        return self.env['hr.employee'].create({
            'name': name,
            'private_phone': '01012345678',
            'identification_id': self._next_national_id(),
            **values,
        })

    def _department(self, name, **values):
        return self.env['hr.department'].create({'name': name, **values})
