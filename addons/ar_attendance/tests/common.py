from datetime import datetime
from itertools import count

from lxml import etree

from odoo import fields
from odoo.tests import TransactionCase

_BADGE_SERIAL = count(1)
_DEVICE_SERIAL = count(1)
_NATIONAL_ID_SERIAL = count(1)


class _Every:
    """Every terminal recorded somebody today, and every one was heard from just now."""

    def __contains__(self, _item):
        return True

    def get(self, _key, _default=None):
        return datetime.max


class TerminalsDeliver:
    """The fixtures' terminals stand for working ones.

    Since a day whose terminal has not delivered waits for it instead of being an
    absence (owner: Maryoutia's dead connection was ten absences). A fixture rarely says when its
    terminal was last heard from, nor scans anybody else in that day, so every test written before
    that rule would read "waiting" where it means "absent". TestTerminalNotDelivered switches this
    off and proves the rule against the real check.
    """
    terminals_deliver = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if cls.terminals_deliver:
            cls.classPatch(type(cls.env['retail.attendance.day']),
                           '_retail_terminal_delivered', lambda *args, **kwargs: True)
            cls.classPatch(type(cls.env['hr.employee']), '_retail_terminals_today',
                           lambda *args, **kwargs: (_Every(), _Every()))


class RetailAttendanceCase(TerminalsDeliver, TransactionCase):
    """Shared fixtures. Employees still have to satisfy ar_hr's mandatory rules, so they
    are built through a helper rather than inline -- a bare create fails on the national ID."""

    def _unique_badge_prefix(self):
        """A badge namespace no terminal will ever produce.

        Terminals enrol staff as small integers from 1, and hr.employee.barcode is unique across
        the database, so any bare numeric badge in a test is a collision waiting for the next
        device to be connected. Two tests have already broken that way.
        """
        return f'TB{next(_BADGE_SERIAL):05d}X'

    def _next_national_id(self):
        return f'29801029{next(_NATIONAL_ID_SERIAL):06d}'

    def _employee(self, name="Attendance Employee", badge=None, **values):
        badge = badge if badge is not None else f'GHB{next(_BADGE_SERIAL):05d}'
        return self.env['hr.employee'].create({
            'name': name,
            'private_phone': '01012345678',
            'identification_id': self._next_national_id(),
            'barcode': badge,
            **values,
        })

    def _department(self, name="Test Branch", **values):
        return self.env['hr.department'].create({'name': name, **values})

    def _device(self, department=None, **values):
        department = department or self._department()
        return self.env['retail.biometric.device'].create({
            'name': values.pop('name', "Test Terminal"),
            'serial_number': values.pop('serial_number', f'SN{next(_DEVICE_SERIAL):06d}'),
            'department_id': department.id,
            **values,
        })

    def _enrol(self, device, device_user_id, employee, **values):
        """Say who a number on a terminal is. This, not barcode, is what matching reads."""
        return self.env['retail.device.enrolment'].create({
            'device_id': device.id,
            'device_user_id': device_user_id,
            'employee_id': employee.id,
            **values,
        })

    def _punch(self, device, device_user_id, when=None, **values):
        return self.env['retail.attendance.punch'].create({
            'device_id': device.id,
            'device_user_id': device_user_id,
            'punch_time': when or fields.Datetime.now(),
            **values,
        })

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login,
            'login': login,
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref(group).id,
            ])],
        })

    def _open_list_as(self, user, model, domain=None, view=None):
        """What the web client reads to show a list to `user`: the list view as that user gets
        it, and web_search_read on exactly its fields.

        A test reading one field at a time as the user misses what breaks a real screen -- a
        column computed through a record the user cannot read. Form covers the form view the
        same way; lists have no such helper in Odoo.
        """
        records = self.env[model].with_user(user)
        arch = records.get_views([(view.id if view else False, 'list')])['views']['list']['arch']
        spec = {}
        for node in etree.fromstring(arch).iter('field'):
            field = records._fields.get(node.get('name'))
            if field is not None:
                spec[field.name] = {'fields': {'display_name': {}}} if field.relational else {}
        return records.web_search_read(domain or [], spec)
