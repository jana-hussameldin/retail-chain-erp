"""Employee numbers issued per branch, from that branch's label: LM1-0001, LM1-0002.

WHY A SEQUENCE PER BRANCH AND NOT ONE COUNTER WITH A PREFIX
A single counter that merely prints a different prefix would still be one series, so the branch
that opened second would start at LM2-0043 because forty-two numbers had been handed out
elsewhere. Each branch counting from one is the whole point of asking for this, and that needs a
counter each.

WHAT HAPPENS WHEN A BRANCH HAS NO LABEL YET
It falls back to the company-wide GH- series rather than inventing a prefix. A branch created this
morning has no label until somebody chooses one, and a made-up prefix is indistinguishable from a
chosen one the moment it is printed on a contract. The same reason the punch label stays empty
rather than guessing a letter.

WHAT THIS DELIBERATELY DOES NOT DO
It does not re-number anybody. The thirty-three employees already carrying GH-0001 and upwards
keep those numbers: an employee code is on signed contracts and on issued payslips, and quietly
re-issuing it changes a number that exists on paper outside this system. Numbers already given
out are history; the branch series starts with the next person hired.
"""
import logging

from odoo import _, api, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

FALLBACK_SEQUENCE = 'retail.employee.code'
BRANCH_SEQUENCE_PREFIX = 'retail.employee.code.'
CODE_PADDING = 4


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    def _retail_owning_branch(self):
        """The labelled site this employee belongs to.

        Walks up the department tree rather than reading department_id directly: a branch split
        into Cashiers / Fresh / Aisles keeps its label on the branch itself, and somebody in a
        sub-department is still hired by that branch. Returns an empty recordset when nothing on
        the way up carries a label, which is the signal to fall back.
        """
        self.ensure_one()
        department = self.department_id
        seen = set()
        while department and department.id not in seen:
            seen.add(department.id)
            if department.branch_code:
                return department
            department = department.parent_id
        return self.env['hr.department']

    @api.model
    def _retail_branch_code_sequence(self, department):
        """The ir.sequence that issues numbers for this branch, created on first use.

        Created on demand rather than seeded per branch in XML, for the reason every other piece
        of branch data here is: branches keep being added, and a <record> each would freeze the
        list at today's ten and make the eleventh branch a code change.
        """
        if not department or not department.branch_code:
            return False
        label = department.branch_code
        code = BRANCH_SEQUENCE_PREFIX + label
        sequence = self.env['ir.sequence'].sudo().search([('code', '=', code)], limit=1)
        if sequence:
            return sequence
        _logger.info("retail: opening the employee-number series for %s as %s-%s",
                     department.display_name, label, '1'.zfill(CODE_PADDING))
        return self.env['ir.sequence'].sudo().create({
            'name': "Retail Chain Employee Code - %s" % department.display_name,
            'code': code,
            'prefix': '%s-' % label,
            'padding': CODE_PADDING,
            'number_next': 1,
            'number_increment': 1,
            'implementation': 'standard',
            # Not scoped to a company even though branches are companies now: the sequence is
            # already one-per-branch by its code, and scoping it as well would let a second,
            # company-filtered lookup miss it and silently open a second series for the same
            # branch.
            'company_id': False,
        })

    # ------------------------------------------------------------------ numbered branches A
    # numbered branch issues the company's own codes, branch number then file number (file 11 at
    # branch 3 is 30011), and never the label series beside them: the two in one branch was how
    # Dokki ended up with codes on two schemes.

    @api.model
    def _retail_numbered_branch(self, department):
        """The department up the tree that carries a branch number, or an empty recordset."""
        seen = set()
        while department and department.id not in seen:
            seen.add(department.id)
            if department.branch_number:
                return department
            department = department.parent_id
        return self.env['hr.department']

    @api.model
    def _retail_file_numbers_in_use(self, branch):
        """Every file number already given out at `branch`: typed on an employee, or readable off a
        code on the branch's scheme. Archived people count -- their number is on paper."""
        employees = self.sudo().with_context(active_test=False).search(
            [('department_id', 'child_of', branch.id)])
        prefix = branch.branch_number
        used = set()
        for employee in employees:
            number = (employee.retail_legacy_job_number or '').strip()
            if number.isdigit():
                used.add(int(number))
            code = employee.employee_code or ''
            if code.startswith(prefix) and code[len(prefix):].isdigit() \
                    and len(code) - len(prefix) >= 4:
                used.add(int(code[len(prefix):]))
        return used

    @api.model
    def _retail_code_taken(self, code):
        return bool(self.sudo().with_context(active_test=False).search_count(
            [('employee_code', '=', code)]))

    @api.model
    def _retail_numbered_branch_code(self, branch, file_number=None, reserved=()):
        """(file number, employee code) for a new employee at a numbered branch.

        A file number HR typed builds the code as given, and is refused if that code already
        belongs to somebody. Without one the branch's next free file number is used: one above the
        highest in use there, stepping over any whose code is somehow taken already.
        """
        if file_number:
            code = branch.retail_employee_code(file_number)
            if code in reserved or self._retail_code_taken(code):
                raise UserError(_(
                    "File number %(number)s at %(branch)s gives the code %(code)s, which another "
                    "employee already has.",
                    number=file_number, branch=branch.display_name, code=code))
            return str(file_number).strip(), code
        candidate = max(self._retail_file_numbers_in_use(branch), default=0) + 1
        for _attempt in range(50):
            code = branch.retail_employee_code(candidate)
            if code not in reserved and not self._retail_code_taken(code):
                return str(candidate), code
            candidate += 1
        raise UserError(_(
            "Could not find a free file number at %(branch)s: the next 50 all give codes already "
            "in use.", branch=branch.display_name))

    @api.model
    def _retail_codes_off_the_scheme(self):
        """Employees at a numbered branch whose code is not that branch's number and a file number.

        Report-only: nobody is renumbered here, because codes are on contracts and payslips. It is
        what the owner reads to decide, branch by branch, whether to align them the way
        deploy/data/-six-branch-roster/align_employee_codes.py did for the first six.
        Returns [(branch, employee, code)].
        """
        found = []
        branches = self.env['hr.department'].sudo().with_context(active_test=False).search(
            [('branch_number', '!=', False)])
        for branch in branches:
            prefix = branch.branch_number
            employees = self.sudo().with_context(active_test=False).search(
                [('department_id', 'child_of', branch.id)], order='employee_code')
            for employee in employees:
                code = employee.employee_code or ''
                on_scheme = (code.startswith(prefix) and code[len(prefix):].isdigit()
                             and len(code) - len(prefix) >= 4)
                if not on_scheme:
                    found.append((branch, employee, code))
        return found

    def _retail_next_branch_code(self, department):
        """Next free number in this branch's series, skipping any already taken.

        Skipping matters for the same reason it does on the company-wide series: an import or a
        migration from an older system can seat a code anywhere in the range, and the counter
        walking into it later surfaces as a raw unique-index error on an unrelated employee's
        save, at whatever moment the counter happens to reach it.
        """
        sequence = self._retail_branch_code_sequence(department)
        if not sequence:
            return False
        employees = self.sudo().with_context(active_test=False)
        for _attempt in range(50):
            code = sequence.next_by_id()
            if not code:
                return False
            if not employees.search_count([('employee_code', '=', code)]):
                return code
        raise UserError(_(
            "Could not allocate an employee number for %(branch)s: the last 50 numbers its series "
            "produced are all in use. Move that branch's Employee Code sequence past the numbers "
            "already taken.",
            branch=department.display_name,
        ))
