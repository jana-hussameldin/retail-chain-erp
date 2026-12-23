from datetime import date
from itertools import count

from lxml import etree
from psycopg2 import IntegrityError

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger
from odoo.tools.safe_eval import safe_eval

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestTravelAllowance(TransactionCase):
    """The policy figures are floors: below is refused, above needs a reason, never a ceiling."""

    # Every trip in these tests happens in September 2026, and the rate table below is dated well
    # before it, so each rate is unambiguously in force.
    RATE_DATE = date(2026, 1, 1)
    POLICY = [
        ('BRANCH_TRANSFER', 'money', 100.0),
        ('BRANCH_MEAL', 'money', 100.0),
        ('GOV_MEAL_DAILY', 'money', 100.0),
        ('GOV_OVERNIGHT', 'money', 300.0),
        ('GOV_TRANSPORT', 'money', 300.0),
        ('GOV_TARIFF_FACTOR', 'factor', 2.0),
    ]

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.from_branch = self._department("Travel Branch A")
        self.to_branch = self._department("Travel Branch B")
        self.employee = self._employee(department_id=self.from_branch.id)
        # HR decides travel.
        self.approver = self._user_in('hr.group_hr_user', 'travel.approver')
        self.hr_manager = self._user_in('hr.group_hr_manager', 'travel.hr')
        self._build_own_rate_table()

    def _build_own_rate_table(self):
        """Give these tests their own rates instead of leaning on the seeded ones.

        The seeded rates are DATA, and the module actively invites HR to change them -- that is
        the entire point of effective_date. So a test that asserts "the transfer allowance is 100"
        against whatever happens to be in the database is asserting something the business is
        free to change, and it will fail for a reason that has nothing to do with the code.

        That is not hypothetical: somebody moved every seeded rate's effective_date to
        from the interface while this module was being built, and four tests went red claiming a
        rate was 0.00. Nothing was broken -- the tests were simply reading production data.

        Archiving first rather than deleting: _in_force searches with the default active_test,
        so archived rows drop out of the lookup, and the rollback at the end of the test puts
        everything back untouched.
        """
        Rate = self.env['retail.travel.rate']
        Rate.search([]).write({'active': False})
        for code, value_type, amount in self.POLICY:
            Rate.create({
                'name': "Test rate %s" % code,
                'code': code,
                'value_type': value_type,
                'amount': amount,
                'effective_date': self.RATE_DATE,
            })

    # ------------------------------------------------------------------ fixtures

    def _department(self, name):
        return self.env['hr.department'].create(
            {'name': name, 'parent_id': self.branches_root.id})

    def _employee(self, **values):
        n = next(_SERIAL)
        return self.env['hr.employee'].create({
            'name': "Traveller %s" % n,
            'private_phone': '01012345678',
            'identification_id': '29801029%06d' % n,
            **values,
        })

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': "%s.%s" % (login, next(_SERIAL)),
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref(group).id])],
        })

    def _ticket(self):
        return self.env['ir.attachment'].create(
            {'name': "ticket-%s.pdf" % next(_SERIAL), 'datas': 'dGlja2V0'})

    def _branch_request(self, with_ticket=True, **values):
        request = self.env['retail.travel.allowance.request'].create({
            'employee_id': self.employee.id,
            'travel_type': 'branch',
            'from_department_id': self.from_branch.id,
            'to_department_id': self.to_branch.id,
            'date_from': date(2026, 9, 1),
            'date_to': date(2026, 9, 1),
            'purpose': "Covering the till for a day.",
            **values,
        })
        request._apply_policy_defaults()
        if with_ticket:
            request.attachment_ids = [(4, self._ticket().id)]
        return request

    # ------------------------------------------------------------------ where it starts and ends

    def _branch_in_its_own_company(self, name):
        """A branch the way this company is actually built: one company under the group, one
        department under الفروع. The parent company is not decoration -- it is what tells a
        branch company apart from the group itself, and the default on From Branch turns on it."""
        group = self.env['res.company'].sudo().search(
            [('parent_id', '=', False)], order='id', limit=1)
        company = self.env['res.company'].create({'name': name, 'parent_id': group.id})
        return self.env['hr.department'].create({
            'name': name, 'parent_id': self.branches_root.id, 'company_id': company.id})

    def _user_seeing_one_company(self, company, login):
        user = self._user_in('hr.group_hr_user', login)
        user.write({'company_ids': [(6, 0, company.ids)], 'company_id': company.id})
        return user

    def test_the_destination_dropdown_reaches_a_branch_of_another_company(self):
        """The list a person picks from, asked for the way the web client asks for it.

        The multi-company rule leaves the department list holding the branch you are standing in,
        which is the one branch a transfer cannot be going to. Without this the destination
        dropdown was empty of anywhere to go.
        """
        here = self._branch_in_its_own_company("Departure Branch")
        there = self._branch_in_its_own_company("Arrival Branch")
        user = self._user_seeing_one_company(here.company_id, 'travel.destination')
        Dept = self.env['hr.department'].with_user(user).with_context(
            allowed_company_ids=here.company_id.ids)

        plain = Dept.web_name_search("Arrival", {'display_name': {}})
        lifted = Dept.with_context(retail_travel_destination=True).web_name_search(
            "Arrival", {'display_name': {}})

        self.assertNotIn(there.id, [row['id'] for row in plain],
                         "the company rule is not filtering, so this test proves nothing")
        self.assertIn(there.id, [row['id'] for row in lifted],
                      "the destination dropdown still cannot see the other branch")

    def test_the_lifted_dropdown_answers_with_a_name_and_nothing_else(self):
        """Elevation is for the list of branch names. Asking it for more has to come back with
        the same two keys, or it becomes a way to read another company's records by asking."""
        here = self._branch_in_its_own_company("Reader Branch")
        there = self._branch_in_its_own_company("Target Branch")
        user = self._user_seeing_one_company(here.company_id, 'travel.spec')

        rows = self.env['hr.department'].with_user(user).with_context(
            allowed_company_ids=here.company_id.ids,
            retail_travel_destination=True,
        ).web_name_search("Target", {'display_name': {}, 'branch_phone_1': {}})

        self.assertTrue(rows)
        self.assertFalse(
            set(rows[0]) - {'id', 'display_name', '__formatted_display_name'},
            "the elevated search returned fields nobody asked it for: %s" % list(rows[0]))
        self.assertEqual(rows[0]['id'], there.id)

    def _destination_domain_the_form_asks_for(self, origin):
        """The domain the client builds for "To Branch", read off the form rather than retyped.

        A test that hardcodes the domain proves the search honours whatever it is handed; it says
        nothing about what the form hands it. Reading the arch and evaluating it against a record
        is the only way the two halves are tested as one.
        """
        form = self.env.ref('ar_travel.view_travel_request_form')
        field = etree.fromstring(form.arch).xpath("//field[@name='to_department_id'][@domain]")
        self.assertTrue(field, "the destination field on the form has no domain at all")
        return safe_eval(field[0].get('domain'), {'from_department_id': origin})

    def test_the_destination_list_leaves_out_the_branch_you_are_already_in(self):
        """A transfer to the branch you are standing in is not a transfer.

        The form asks for the destination with the origin excluded, so the exclusion is tested
        the way the client applies it: as a domain handed to the search. That matters here more
        than it looks -- the destination search runs elevated, and an elevation that dropped the
        domain on its way to super would hand back every branch including this one.
        """
        here = self._branch_in_its_own_company("Origin Branch")
        there = self._branch_in_its_own_company("Destination Branch")
        user = self._user_seeing_one_company(here.company_id, 'travel.exclude')

        rows = self.env['hr.department'].with_user(user).with_context(
            allowed_company_ids=here.company_id.ids,
            retail_travel_destination=True,
        ).web_name_search("Branch", {'display_name': {}},
                          domain=self._destination_domain_the_form_asks_for(here.id))

        found = [row['id'] for row in rows]
        self.assertNotIn(here.id, found, "the origin branch is still offered as a destination")
        self.assertIn(there.id, found, "excluding the origin also removed everywhere else")

    def test_the_lifted_dropdown_is_no_oracle(self):
        """Searched as superuser, a domain on anything but the id would answer questions the
        user may not ask -- here, whether some branch's manager is called this."""
        Dept = self.env['hr.department'].with_user(self.approver).with_context(
            retail_travel_destination=True)
        answer = Dept.web_name_search("", {'display_name': {}},
                                      domain=[('manager_id.name', '=', 'nobody by this name')])
        self.assertTrue(answer, "a condition beyond the id must be dropped, not applied")

    def test_an_empty_origin_narrows_nothing(self):
        """Before anyone picks a starting branch the domain carries ('id', '!=', False), which
        matches every record. A new form has to offer the whole list, not an empty one."""
        here = self._branch_in_its_own_company("Unset Origin")
        there = self._branch_in_its_own_company("Still Offered")
        user = self._user_seeing_one_company(here.company_id, 'travel.unset')

        rows = self.env['hr.department'].with_user(user).with_context(
            allowed_company_ids=here.company_id.ids,
            retail_travel_destination=True,
        ).web_name_search("", {'display_name': {}},
                          domain=self._destination_domain_the_form_asks_for(False))

        found = [row['id'] for row in rows]
        self.assertIn(here.id, found)
        self.assertIn(there.id, found)

    def test_the_form_actually_asks_for_the_destination_that_way(self):
        """The exclusion lives in the view, so the two tests above only mean something while the
        view still carries it. This is the half that would rot silently."""
        form = self.env.ref('ar_travel.view_travel_request_form')
        arch = etree.fromstring(form.arch)
        field = arch.xpath("//field[@name='to_department_id'][@domain]")

        self.assertTrue(field, "the destination field on the form has no domain at all")
        domain = field[0].get('domain')
        self.assertIn('from_department_id', domain,
                      "the destination list no longer excludes the branch being left")
        self.assertIn('work_location_id', domain,
                      "the destination list stopped restricting itself to branches")

    def test_nothing_else_sees_across_companies(self):
        """The elevation is one flag on one field. An ordinary department dropdown, and an
        ordinary search, stay exactly as restricted as they were."""
        here = self._branch_in_its_own_company("Own Branch")
        there = self._branch_in_its_own_company("Other Branch")
        user = self._user_seeing_one_company(here.company_id, 'travel.scope')
        Dept = self.env['hr.department'].with_user(user).with_context(
            allowed_company_ids=here.company_id.ids)

        self.assertNotIn(there.id, Dept.search([]).ids)
        self.assertNotIn(there.id, [row[0] for row in Dept.name_search("Other")])

    def test_a_transfer_to_another_company_saves_and_reads_back(self):
        """What happens after the choice is made. Odoo evaluates a many2one's display_name as
        superuser, so the stored value shows its name without anything here helping it."""
        here = self._branch_in_its_own_company("From Co")
        there = self._branch_in_its_own_company("To Co")
        user = self._user_seeing_one_company(here.company_id, 'travel.saved')
        request = self._branch_request(from_department_id=here.id, to_department_id=there.id)

        shown = request.with_user(user).with_context(
            allowed_company_ids=here.company_id.ids).read(['to_department_id'])

        self.assertEqual(shown[0]['to_department_id'][0], there.id)
        self.assertIn("To Co", shown[0]['to_department_id'][1])

    # ------------------------------------------------------------------ the default

    def test_the_starting_branch_is_filled_in_from_the_company_being_viewed(self):
        """Standing in a branch means that branch is allowed to you and picked in the switcher,
        so the default is looked up under exactly those conditions: a search that the reader
        could not have run themselves would fill the field with something they cannot read."""
        branch = self._branch_in_its_own_company("Default Branch")
        self.env.user.sudo().company_ids = [(4, branch.company_id.id)]

        default = self.env['retail.travel.allowance.request'].with_company(
            branch.company_id).with_context(
            allowed_company_ids=branch.company_id.ids).default_get(['from_department_id'])

        self.assertEqual(default.get('from_department_id'), branch.id)

    def test_nothing_is_filled_in_on_the_parent_company(self):
        """Somebody looking at the whole group is not standing in any one branch, and a guess
        there is a figure somebody has to notice and undo rather than one they made."""
        parent = self.env.company.sudo()
        while parent.parent_id:
            parent = parent.parent_id

        default = self.env['retail.travel.allowance.request'].with_company(
            parent).default_get(['from_department_id'])

        self.assertFalse(default.get('from_department_id'))

    # ------------------------------------------------------------------ the comparison on screen

    def test_the_policy_table_puts_each_figure_beside_its_own(self):
        """It was a paragraph of "policy 100.00 / granted 120.00" lines, which is the one shape
        that stops a reader comparing two numbers -- especially in Arabic, where the figures and
        the slash run the other way to the text around them."""
        request = self._branch_request()

        table = request.policy_table

        self.assertIn('<table', table)
        self.assertIn("Transfer allowance", table)
        self.assertIn("Meal allowance", table)
        self.assertEqual(table.count('<tr>'), 3, "a header row and one row per policy figure")

    def test_granting_above_the_policy_is_marked_and_the_difference_is_shown(self):
        request = self._branch_request()
        request.transfer_allowance = 150.0

        table = request.policy_table

        self.assertIn("Above policy, reason required", table)
        self.assertIn("+", table, "the difference is not shown with its sign")

    def test_granting_below_the_policy_is_marked_as_below(self):
        """Below is refused on submission. It still has to be legible before then, because the
        person fixing it is reading this table to find out which line is wrong."""
        request = self._branch_request()
        request.transfer_allowance = 60.0

        self.assertIn("Below the approved figure", request.policy_table)

    def test_the_plain_text_summary_survives_for_the_refusal_dialog(self):
        """A UserError dialog cannot render markup, so the same calculation keeps a text form."""
        request = self._branch_request()
        request.transfer_allowance = 150.0

        with self.assertRaises(ValidationError) as caught:
            request.action_submit()

        message = str(caught.exception)
        self.assertNotIn('<table', message, "the dialog is showing raw markup")
        self.assertIn("policy", message.lower())

    # ------------------------------------------------------------------ the floor rule

    def test_policy_figures_are_applied_as_defaults(self):
        request = self._branch_request()
        self.assertEqual(request.transfer_allowance, 100.0)
        self.assertEqual(request.branch_meal_allowance, 100.0)
        self.assertEqual(request.total_amount, 200.0)
        self.assertFalse(request.above_policy)

    def test_granting_below_the_policy_is_refused_and_names_the_figure(self):
        request = self._branch_request()
        request.transfer_allowance = 60.0
        with self.assertRaises(ValidationError) as caught:
            request.action_submit()
        message = str(caught.exception)
        self.assertIn("60", message)
        self.assertIn("100", message, "the refusal must name the approved figure")

    def test_granting_above_the_policy_is_allowed_but_needs_a_reason(self):
        """The rule the user gave for every case: exceptions are expected, and they are recorded."""
        request = self._branch_request()
        request.transfer_allowance = 250.0
        self.assertTrue(request.above_policy)

        with self.assertRaises(ValidationError):
            request.action_submit()

        request.increase_reason = "Fourth time this month; agreed with the operations manager."
        request.action_submit()
        self.assertEqual(request.state, 'submitted')
        self.assertEqual(request.transfer_allowance, 250.0,
                         "an approved exception must not be pulled back to the policy figure")

    def test_reapplying_defaults_never_lowers_a_deliberate_increase(self):
        request = self._branch_request()
        request.transfer_allowance = 400.0
        request.increase_reason = "Agreed."
        request._apply_policy_defaults()
        self.assertEqual(request.transfer_allowance, 400.0)

    # ------------------------------------------------------------------ evidence The test that used
    # to sit here asserted a request CANNOT be submitted without documents. That rule was withdrawn
    # deliberately, so the test went with it -- left in place it would keep pinning the old
    # behaviour as though it were still wanted, which is the trap already recorded against the team
    # leader record rule. What replaced it is at the end of this file: the request goes through, and
    # it is marked as having nothing behind it.

    # ------------------------------------------------------------------ the workflow

    def test_the_branch_manager_cannot_approve_only_hr_can(self):
        request = self._branch_request()
        request.action_submit()

        branch_manager = self._user_in(
            'ar_hr.group_team_leader', 'travel.branchmgr')
        with self.assertRaises(UserError):
            request.with_user(branch_manager).action_approve()

        request.with_user(self.approver).action_approve()
        self.assertEqual(request.state, 'approved')
        self.assertEqual(request.approved_by, self.approver)

    def test_payment_needs_hr_and_cannot_precede_approval(self):
        request = self._branch_request()
        request.action_submit()

        with self.assertRaises(UserError):
            request.with_user(self.hr_manager).action_mark_paid()

        request.with_user(self.approver).action_approve()
        branch_manager = self._user_in('ar_hr.group_team_leader', 'travel.pay.bm')
        with self.assertRaises(UserError):
            request.with_user(branch_manager).action_mark_paid()

        request.with_user(self.hr_manager).action_mark_paid()
        self.assertEqual(request.state, 'paid')

    def test_a_refusal_without_a_reason_is_refused(self):
        request = self._branch_request()
        request.action_submit()
        with self.assertRaises(UserError):
            request.with_user(self.approver).action_refuse()

        request.refusal_reason = "The cover was arranged internally."
        request.with_user(self.approver).action_refuse()
        self.assertEqual(request.state, 'refused')

    def test_a_paid_request_is_frozen_except_its_payment_reference(self):
        request = self._branch_request()
        request.action_submit()
        request.with_user(self.approver).action_approve()
        request.with_user(self.hr_manager).action_mark_paid()

        with self.assertRaises(UserError):
            request.transfer_allowance = 500.0
        with self.assertRaises(UserError):
            request.action_reset_to_draft()

        request.payment_reference = "CASH-2026-0912"
        self.assertEqual(request.payment_reference, "CASH-2026-0912")

    def test_deleting_the_employee_does_not_take_the_money_records_with_it(self):
        """A paid request is the record of money that left the company. Deleting the person used
        to delete it too, without a word; now the deletion is refused and archiving is the way."""
        request = self._branch_request()
        request.action_submit()
        request.with_user(self.approver).action_approve()
        request.with_user(self.hr_manager).action_mark_paid()

        with self.assertRaises(IntegrityError) as refused, mute_logger('odoo.sql_db'):
            self.employee.unlink()

        self.assertIn('retail_travel_allowance_request', str(refused.exception))
        self.assertTrue(request.exists())
        self.assertEqual(request.state, 'paid')

    # ------------------------------------------------------------------ governorate travel

    def test_governorate_travel_is_blocked_while_the_tariff_table_is_empty(self):
        """The table ships empty on purpose, and the block has to say which governorate is missing
        rather than quietly computing a zero allowance."""
        governorate = self.env['retail.governorate.tariff'].create({
            'name': "Test Governorate", 'tariff': 75.0,
            'effective_date': date(2024, 1, 1),
        })
        request = self.env['retail.travel.allowance.request'].create({
            'employee_id': self.employee.id,
            'travel_type': 'governorate',
            'governorate_id': governorate.id,
            'date_from': date(2026, 9, 1),
            'date_to': date(2026, 9, 3),
            'purpose': "Regional stocktake.",
        })
        request._apply_policy_defaults()
        request.attachment_ids = [(4, self._ticket().id)]

        self.assertEqual(request.days, 3, "an inclusive trip of 1-3 September is three days")
        # tariff 75 x factor 2 x 3 days
        self.assertEqual(request.travel_allowance, 450.0)
        # 100 a day x 3 days
        self.assertEqual(request.meal_allowance, 300.0)
        self.assertEqual(request.transport_allowance, 300.0)
        self.assertFalse(request.tariff_missing)
        request.action_submit()
        self.assertEqual(request.state, 'submitted')

    def test_a_governorate_with_no_tariff_cannot_be_submitted(self):
        governorate = self.env['retail.governorate.tariff'].create({
            'name': "Late Governorate", 'tariff': 50.0,
            'effective_date': date(2030, 1, 1),   # not in force on the trip date
        })
        request = self.env['retail.travel.allowance.request'].create({
            'employee_id': self.employee.id,
            'travel_type': 'governorate',
            'governorate_id': governorate.id,
            'date_from': date(2026, 9, 1),
            'date_to': date(2026, 9, 2),
            'purpose': "Trip before the fare was approved.",
        })
        request._apply_policy_defaults()
        request.attachment_ids = [(4, self._ticket().id)]

        self.assertTrue(request.tariff_missing)
        with self.assertRaises(UserError) as caught:
            request.action_submit()
        self.assertIn("Late Governorate", str(caught.exception))

    def test_the_overnight_allowance_only_applies_when_there_is_an_overnight(self):
        governorate = self.env['retail.governorate.tariff'].create({
            'name': "Overnight Governorate", 'tariff': 50.0,
            'effective_date': date(2024, 1, 1),
        })
        request = self.env['retail.travel.allowance.request'].create({
            'employee_id': self.employee.id,
            'travel_type': 'governorate',
            'governorate_id': governorate.id,
            'date_from': date(2026, 9, 1),
            'date_to': date(2026, 9, 2),
            'purpose': "Overnight visit.",
        })
        request._apply_policy_defaults()
        self.assertEqual(request.overnight_allowance, 0.0)

        request.has_overnight = True
        request._apply_policy_defaults()
        self.assertEqual(request.overnight_allowance, 300.0)

        # ... and it is a floor here too, not a fixed price.
        request.overnight_allowance = 750.0
        self.assertTrue(request.above_policy)

    # ------------------------------------------------------------------ shape

    def test_a_trip_between_the_same_two_branches_is_refused(self):
        with self.assertRaises(ValidationError):
            self._branch_request(to_department_id=self.from_branch.id)

    def test_a_return_before_departure_is_refused(self):
        with self.assertRaises(ValidationError):
            self._branch_request(date_to=date(2026, 8, 1))

    def test_rates_supersede_by_date_rather_than_being_edited(self):
        """A trip settled before a rise must still reconcile against the older figure."""
        Rate = self.env['retail.travel.rate']
        Rate.create({
            'name': "Branch transfer allowance (raised)", 'code': 'BRANCH_TRANSFER',
            'value_type': 'money', 'amount': 150.0, 'effective_date': date(2027, 1, 1),
        })
        self.assertEqual(Rate._value('BRANCH_TRANSFER', date(2026, 9, 1)), 100.0)
        self.assertEqual(Rate._value('BRANCH_TRANSFER', date(2027, 6, 1)), 150.0)

    def test_a_rate_not_yet_in_force_reads_as_nothing_rather_than_as_the_old_one(self):
        """The failure mode somebody walked into for real, pinned down as a test.

        Moving a rate's effective_date into the future does not leave the previous figure
        standing -- it leaves NO figure in force, so every floor evaluates to zero and a request
        can be submitted claiming nothing. Raising a rate is meant to be a new row; editing the
        date on the existing one silently switches the policy off until that date arrives.
        """
        Rate = self.env['retail.travel.rate']
        # A date of its own: the unique constraint spans (code, effective_date) and does NOT
        # exclude archived rows, so reusing a date the seeded row happens to hold collides with
        # something the test cannot see.
        moved_to = date(2026, 11, 30)
        Rate.search([('code', '=', 'BRANCH_TRANSFER'), ('active', '=', True)]).write(
            {'effective_date': moved_to})

        self.assertEqual(Rate._value('BRANCH_TRANSFER', date(2026, 9, 1)), 0.0)
        self.assertEqual(Rate._value('BRANCH_TRANSFER', date(2026, 12, 5)), 100.0)

    # ------------------------------------------------------------ documents are asked, not demanded

    def test_a_request_can_be_submitted_without_documents(self):
        """The guarantee moved rather than went.

        Refusing submission outright blocked a legitimate case: the tickets are not always in hand
        when the journey is arranged. Same correction as the phone number and the national ID --
        a blocked legitimate path is worse than a visible incomplete one.
        """
        request = self._branch_request(with_ticket=False)
        self.assertFalse(request.attachment_ids)

        request.action_submit()

        self.assertEqual(request.state, 'submitted')
        self.assertTrue(request.documents_missing,
                        "it goes through, and it says it went through with nothing behind it")

    def test_attaching_a_document_clears_the_mark(self):
        request = self._branch_request(with_ticket=False)
        self.assertTrue(request.documents_missing)

        request.attachment_ids = [(4, self._ticket().id)]

        self.assertFalse(request.documents_missing)

    def test_a_request_with_no_documents_is_findable(self):
        """Stored so it can be filtered on: a flag nobody can list is not a reminder."""
        request = self._branch_request(with_ticket=False)
        request.action_submit()

        found = self.env['retail.travel.allowance.request'].search([
            ('documents_missing', '=', True), ('id', '=', request.id),
        ])
        self.assertEqual(found, request)

    def test_a_request_with_documents_is_not_marked(self):
        request = self._branch_request()
        self.assertFalse(request.documents_missing)

    # ------------------------------------------------------------ a hidden button explains itself

    def test_somebody_without_the_role_is_told_why_there_are_no_buttons(self):
        """Odoo strips a button the reader's groups disallow, so a non-approver opens a submitted
        request and finds nothing at all -- no button, no explanation, and no way to tell a
        missing right from a broken screen. That is what was reported."""
        request = self._branch_request()
        request.action_submit()

        # The traveller themself: may read the request, may not decide it.
        outsider = self._user_in('base.group_user', 'travel.outsider')
        self.employee.user_id = outsider
        hint = request.with_user(outsider).approval_hint

        self.assertTrue(hint)
        self.assertIn("HR", hint)

    def test_hr_decides_a_branch_request_and_the_general_manager_does_not(self):
        """HR does all the work but the payroll's and the overtime's
        approval; the operations manager, who decided travel, has left."""
        request = self._branch_request()
        request.action_submit()
        gm = self._user_in('ar_hr.group_ceo', 'travel.gm.not.his')
        with self.assertRaises(UserError):
            request.with_user(gm).action_approve()
        officer = self._user_in('hr.group_hr_user', 'travel.hr.officer')
        self.assertFalse(request.with_user(officer).approval_hint)
        request.with_user(officer).action_approve()
        self.assertEqual(request.approved_by, officer)

    def test_nobody_decides_a_request_they_submitted(self):
        officer = self._user_in('hr.group_hr_user', 'travel.hr.self')
        request = self._branch_request()
        request.with_user(officer).action_submit()
        self.assertIn("You submitted", request.with_user(officer).approval_hint)
        with self.assertRaises(UserError):
            request.with_user(officer).action_approve()
        request.with_user(self.approver).action_approve()
        self.assertEqual(request.state, 'approved')

    def test_the_approver_gets_no_such_message(self):
        request = self._branch_request()
        request.action_submit()

        self.assertFalse(request.with_user(self.approver).approval_hint,
                         "somebody who can act needs no explanation for buttons they can see")

    def test_a_draft_request_says_nothing_about_approval(self):
        request = self._branch_request()
        outsider = self._user_in('hr.group_hr_manager', 'travel.outsider.draft')
        self.assertFalse(request.with_user(outsider).approval_hint,
                         "nothing is waiting on anybody until it is submitted")

    def test_approval_moves_the_state_and_only_then_allows_payment(self):
        """The order the policy states: approval comes before the money."""
        request = self._branch_request()
        request.action_submit()
        self.assertEqual(request.state, 'submitted')

        with self.assertRaises(UserError):
            request.with_user(self.hr_manager).action_mark_paid()

        request.with_user(self.approver).action_approve()
        self.assertEqual(request.state, 'approved')
        self.assertEqual(request.approved_by, self.approver)
        self.assertTrue(request.approved_on)

        request.with_user(self.hr_manager).action_mark_paid()
        self.assertEqual(request.state, 'paid')

    # ------------------------------------------------------------ a mis-click can be undone

    def _approved(self):
        request = self._branch_request()
        request.action_submit()
        request.with_user(self.approver).action_approve()
        return request

    def test_a_hand_payment_that_settled_nothing_can_be_reversed(self):
        """Approve and Mark as Paid sit next to each other, and pressing the second takes the
        allowance off the payslip. That happened five seconds after an approval, and there was no
        way back: the freeze on a paid request blocked the very change that would undo it."""
        request = self._approved()
        request.with_user(self.hr_manager).action_mark_paid()
        self.assertEqual(request.state, 'paid')

        request.with_user(self.hr_manager).action_unpay()

        self.assertEqual(request.state, 'approved')
        self.assertFalse(request.paid_by)
        self.assertFalse(request.paid_on)

    def test_a_payment_with_a_reference_cannot_be_reversed(self):
        """A payment somebody can point at is a fact. The answer to a wrong one is a correction."""
        request = self._approved()
        request.with_user(self.hr_manager).action_mark_paid()
        request.with_user(self.hr_manager).write({'payment_reference': 'TRF-91823'})

        with self.assertRaises(UserError) as caught:
            request.with_user(self.hr_manager).action_unpay()
        self.assertIn("TRF-91823", str(caught.exception))
        self.assertEqual(request.state, 'paid')

    def test_only_hr_can_reverse_a_payment(self):
        request = self._approved()
        request.with_user(self.hr_manager).action_mark_paid()

        branch_manager = self._user_in('ar_hr.group_team_leader', 'travel.unpay.bm')
        with self.assertRaises(UserError):
            request.with_user(branch_manager).action_unpay()
        self.assertEqual(request.state, 'paid')

    def test_an_approved_request_cannot_be_reversed_it_was_never_paid(self):
        request = self._approved()
        with self.assertRaises(UserError):
            request.with_user(self.hr_manager).action_unpay()

    def test_the_freeze_still_holds_for_everything_else(self):
        """Reversing is one transition reached one way. Nothing else moves on a paid request."""
        request = self._approved()
        request.with_user(self.hr_manager).action_mark_paid()

        with self.assertRaises(UserError):
            request.write({'transfer_allowance': 999.0})
        with self.assertRaises(UserError):
            request.write({'state': 'draft'})

    # ------------------------------------------------------------------ branch dropdowns
    def test_the_branch_fields_offer_branches_and_not_the_sections_inside_them(self):
        """A transfer filed against التشغيل or الكاشير reads as a branch it is not."""
        section = self.env['hr.department'].create({
            'name': "Cashiers", 'parent_id': self.from_branch.id,
        })
        model = self.env['retail.travel.allowance.request']
        offered = self.env['hr.department'].search(
            safe_eval(model._fields['from_department_id'].domain)
        )
        self.assertIn(self.from_branch, offered)
        self.assertNotIn(section, offered)
        self.assertNotIn(self.branches_root, offered)

    def test_the_branch_domain_only_names_fields_this_module_depends_on(self):
        """The domain must not reach into a module ar_travel does not depend on.

        It used to filter on hr.department.branch_company_id, which belongs to
        ar_branch_management. Odoo orders modules by dependency depth, so ar_travel loads
        first and that field is not in the registry yet -- view validation then failed and
        took the whole upgrade down with it, with "Unknown field".

        Nothing caught it because the server is upgraded one module at a time, and by then
        the field is on the model: checking that it exists proves nothing, so this checks
        which module puts it there.
        """
        closure = {'ar_travel'}
        frontier = ['ar_travel']
        while frontier:
            names = self.env['ir.module.module.dependency'].search([
                ('module_id.name', 'in', frontier),
            ]).mapped('name')
            frontier = [n for n in names if n not in closure]
            closure.update(frontier)

        department = self.env['hr.department']
        request = self.env['retail.travel.allowance.request']
        for field_name in ('from_department_id', 'to_department_id'):
            for term in safe_eval(request._fields[field_name].domain):
                if not isinstance(term, (list, tuple)):
                    continue
                field = department._fields.get(term[0])
                self.assertIsNotNone(
                    field, "%s filters hr.department on %r, which is not a field"
                    % (field_name, term[0]))
                self.assertTrue(
                    set(field._modules) & closure,
                    "%s filters on hr.department.%s, defined by %s -- none of which "
                    "ar_travel depends on. The upgrade will fail on load order."
                    % (field_name, term[0], ', '.join(field._modules)))

    # ------------------------------------------------------------ who decides an HR officer's trip

    def _hr_traveller(self):
        """An HR officer travelling: another HR officer decides his money."""
        officer = self._user_in('hr.group_hr_user', 'travel.hr.traveller')
        traveller = self._employee(user_id=officer.id)
        request = self._branch_request(employee_id=traveller.id)
        request.action_submit()
        return request, officer

    def test_a_traveller_never_decides_his_own_trip_even_raised_by_somebody_else(self):
        request, officer = self._hr_traveller()
        with self.assertRaises(UserError):
            request.with_user(officer).action_approve()
        self.assertEqual(request.state, 'submitted')
        request.with_user(self.approver).action_approve()
        self.assertEqual(request.state, 'approved')

    def test_hr_refuses_through_the_dialog_with_the_reason(self):
        request, _officer = self._hr_traveller()
        action = request.with_user(self.approver).action_open_refusal()
        self.assertEqual(action['res_model'], 'retail.travel.refusal')
        refusal = self.env['retail.travel.refusal'].with_user(self.approver).with_context(
            action['context']).create({'reason': "The branch covers it."})
        refusal.action_refuse()
        self.assertEqual(request.state, 'refused')
        self.assertEqual(request.refusal_reason, "The branch covers it.")
        self.assertEqual(request.approved_by, self.approver)

    def test_the_refusal_dialog_still_checks_who_decides(self):
        request, officer = self._hr_traveller()
        branch_manager = self._user_in('ar_hr.group_team_leader', 'travel.bm.refuses')
        with self.assertRaises(UserError):
            request.with_user(branch_manager).action_open_refusal()
        # The traveller may open the dialog, but his own trip is not his to decide.
        refusal = self.env['retail.travel.refusal'].with_user(officer).create(
            {'request_ids': request.ids, 'reason': "No."})
        with self.assertRaises(UserError):
            refusal.action_refuse()
        self.assertEqual(request.state, 'submitted')

    def test_the_hint_names_whoever_actually_decides(self):
        """Shown to whoever may not decide; whoever may sees the buttons instead."""
        plain = self._branch_request()
        plain.action_submit()
        self.assertFalse(plain.with_user(self.approver).approval_hint,
                         "HR decides this one, so it gets the buttons")
        gm = self._user_in('ar_hr.group_ceo', 'travel.gm.hint')
        self.assertIn("HR", plain.with_user(gm).approval_hint)
