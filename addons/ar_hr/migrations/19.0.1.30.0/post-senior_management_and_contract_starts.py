"""The owner's review, , on data the code alone does not reach.

IMPORT NOTES
Ten employees' "previous experience" held the August import's note, in English: see
_move_import_notes.

SENIOR MANAGEMENT
The list is the owner, هشام نبيل, هاني فؤاد and وائل منير, in that order. The owner's own
employee record had been archived that morning from the departures screen (reason "مطرود") and
the owner asked for it back; وائل منير was added to the three, off the lists and the payroll run
like them. _retail_mark_executives stops for good once its names are found, so a name added
later is flagged here.

CONTRACT STARTS
Seventeen active people had a hire date and no contract start, and My Tasks and the employee
file said "no contract start date" about every one of them --. With one contract each, the first contract starts on the hire date.
"""
import logging
import re

from markupsafe import Markup

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Users = env['res.users']
    Employee = env['hr.employee'].with_context(active_test=False)

    owner_users = Users.with_context(active_test=False).search(
        [('login', 'in', Users.OWNER_LOGINS)])
    owner = Employee.search([('user_id', 'in', owner_users.ids)], order='id', limit=1)
    if owner and not owner.active:
        owner.write({'active': True, 'departure_reason_id': False, 'departure_date': False,
                     'departure_description': False})
        _logger.info("Senior management: the owner's record %s is active again", owner.id)
    if owner and not owner.retail_is_executive:
        owner.retail_is_executive = True

    key = Users._retail_name_key
    for name in Users.EXECUTIVE_NAMES:
        people = Employee.search([('active', '=', True)]).filtered(
            lambda employee: key(employee.name) == key(name))
        if len(people) == 1:
            if not people.retail_is_executive:
                people.retail_is_executive = True
                _logger.info("Senior management: %s flagged", name)
        elif not Employee.search([('retail_is_executive', '=', True)]).filtered(
                lambda employee: key(employee.name) == key(name)):
            _logger.warning("Senior management: %s matches %d active employees; skipped",
                            name, len(people))
    Users._retail_rank_executives()

    filled = 0
    for employee in Employee.search([('active', '=', True), ('hire_date', '!=', False),
                                     ('contract_date_start', '=', False)]):
        if len(employee.version_ids) == 1:
            employee.version_id.contract_date_start = employee.hire_date
            filled += 1
    _logger.info("Contract starts: %d filled in from the hire date", filled)

    _move_import_notes(env)


# What the August import wrote into "previous experience". Not experience at all: a note about the
# import, in English. It goes to the employee's history in Arabic, and the field is left for the
# experience it is named for.
IMPORT_NOTE = re.compile(
    r'Imported from the head-office biometric terminal on (?P<day>[\d-]+)\.\s*'
    r'Device user id: (?P<number>\S+) \| name on device: "(?P<name>[^"]*)"\s*'
    r'(?P<card>Card number not yet collected:[^\n]*)?\s*$')


def _move_import_notes(env):
    Employee = env['hr.employee'].with_context(active_test=False)
    moved = 0
    for employee in Employee.search([('previous_experience', '=like', 'Imported from%')]):
        match = IMPORT_NOTE.match(employee.previous_experience.strip())
        if not match:
            _logger.warning("Import note on employee %s not recognised; left", employee.id)
            continue
        lines = [
            'سُجّل من جهاز بصمة الإدارة يوم %s.' % match['day'],
            "رقمه على الجهاز: %s، واسمه على الجهاز: «%s»." % (match['number'], match['name']),
        ]
        if match['card']:
            lines.append('لم يُجمع رقم البطاقة وقتها، وفُتح تذكير على الملف حتى يُستكمل.')
        employee.message_post(body=Markup('<br/>').join(lines), message_type='comment',
                              subtype_xmlid='mail.mt_note')
        employee.previous_experience = False
        moved += 1
    _logger.info("Import notes: %d moved out of previous experience", moved)
