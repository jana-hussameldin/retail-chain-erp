import importlib.util
import os
from datetime import date
from itertools import count

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)

# The list as HR reads it, kept here rather than derived from the data file: a test that builds
# its expectation from the thing it is checking agrees with itself no matter what either says.
GOVERNORATES = [
    'القاهرة', 'الجيزة', 'الإسكندرية', 'القليوبية', 'الشرقية', 'الدقهلية', 'البحيرة',
    'المنوفية', 'الغربية', 'كفر الشيخ', 'دمياط', 'بورسعيد', 'الإسماعيلية', 'السويس',
    'شمال سيناء', 'جنوب سيناء', 'البحر الأحمر', 'مطروح', 'الوادي الجديد', 'الفيوم',
    'بني سويف', 'المنيا', 'أسيوط', 'سوهاج', 'قنا', 'الأقصر', 'أسوان',
]


@tagged('post_install', '-at_install')
class TestGovernorateTariff(TransactionCase):
    """A governorate on the list with no approved fare, which is not the same as a fare of zero.

    The table used to hold only what HR had priced, so every other governorate was refused by a
    message that told nobody which ones were missing. Seeding them at zero would have been worse:
    a zero fare pays nothing for a real journey and reads exactly like a decision. The rows are
    seeded and marked instead, and the mark is what keeps a request from being submitted.
    """

    def setUp(self):
        super().setUp()
        self.Tariff = self.env['retail.governorate.tariff']
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.employee = self._employee()

    def _employee(self, **values):
        n = next(_SERIAL)
        return self.env['hr.employee'].create({
            'name': "Governorate Traveller %s" % n,
            'private_phone': '01012345678',
            'identification_id': '29801029%06d' % n,
            'department_id': self.env['hr.department'].create(
                {'name': "Gov Branch %s" % n, 'parent_id': self.branches_root.id}).id,
            **values,
        })

    def _request(self, governorate):
        request = self.env['retail.travel.allowance.request'].create({
            'employee_id': self.employee.id,
            'travel_type': 'governorate',
            'governorate_id': governorate.id,
            'date_from': date(2026, 9, 1),
            'date_to': date(2026, 9, 2),
            'purpose': "Collecting a delivery from the depot.",
        })
        request._apply_policy_defaults()
        request.attachment_ids = [(4, self.env['ir.attachment'].create(
            {'name': "ticket-%s.pdf" % next(_SERIAL), 'datas': 'dGlja2V0'}).id)]
        return request

    # ------------------------------------------------------------------ the seeded list

    def test_all_twenty_seven_governorates_are_on_file(self):
        names = self.Tariff.with_context(active_test=False).search([]).mapped('name')

        self.assertEqual(sorted(names), sorted(GOVERNORATES),
                         "the tariff table does not hold exactly Egypt's governorates")
        self.assertEqual(len(names), 27)

    def test_every_seeded_governorate_carries_no_fare_and_says_so(self):
        seeded = self.Tariff.search([('tariff', '=', 0.0)])

        self.assertTrue(seeded, "nothing was seeded")
        self.assertTrue(all(seeded.mapped('tariff_unknown')),
                        "a row with no fare is not marked as awaiting one")

    def test_every_row_applies_from_the_start_of_the_year(self):
        """A fare is found by effective_date <= the date of the trip, so a row dated the day it
        was installed refuses the journeys already made that year."""
        seeded = self.Tariff.search([('tariff_unknown', '=', True)])

        self.assertTrue(all(row.effective_date == date(2026, 1, 1) for row in seeded))

    def test_there_is_exactly_one_cairo_and_it_is_spelled_correctly(self):
        """Found by name and by external id, not by code.

        On a database that already had a Cairo typed by hand the migration adopts that row, and
        an adopted row keeps the code HR gave it -- 56 on production, not the seed's C. The code
        belongs to HR; what has to hold is that there is one Cairo, spelled right, and that the
        seed's external id points at it.
        """
        cairo = self.Tariff.with_context(active_test=False).search([('name', '=', 'القاهرة')])

        self.assertEqual(len(cairo), 1)
        self.assertEqual(self.env.ref('ar_travel.gov_cairo'), cairo)
        self.assertFalse(self.Tariff.search([('name', '=', 'قاهره')]),
                         "the misspelled row is still on the table")

    # ------------------------------------------------------------------ adopting the typed row

    def _run_the_adoption_migration(self):
        """Call the migration the way Odoo does, from its own file.

        Imported by path rather than reimplemented here: a migration is not an importable module,
        and the only version of this logic worth testing is the one that will actually run. It is
        raw SQL because a pre-migration runs before its own module's models exist -- which is how
        the first attempt at it failed on production.
        """
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'migrations', '19.0.1.4.0', 'pre-adopt_the_hand_typed_cairo_row.py')
        spec = importlib.util.spec_from_file_location('adopt_cairo', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, '19.0.1.3.0')
        self.env.invalidate_all()
        return module

    def _forget_the_seeded_cairo(self):
        """Put the database back to what a live one looked like before this version: a row
        somebody typed, with a fare, and no external id."""
        seeded = self.env.ref('ar_travel.gov_cairo')
        self.env['ir.model.data'].search([
            ('module', '=', 'ar_travel'), ('name', '=', 'gov_cairo')]).unlink()
        seeded.unlink()
        return self.Tariff.create({
            'name': 'قاهره', 'code': 'C', 'tariff': 45.0,
            'effective_date': date(2026, 9, 14)})

    def test_the_hand_typed_row_is_adopted_and_keeps_its_fare(self):
        typed = self._forget_the_seeded_cairo()

        self._run_the_adoption_migration()

        typed.invalidate_recordset()
        self.assertEqual(typed.name, 'القاهرة', "the spelling was not corrected")
        self.assertEqual(typed.tariff, 45.0, "the approved fare was lost")
        self.assertFalse(typed.tariff_unknown)
        self.assertEqual(self.env.ref('ar_travel.gov_cairo'), typed,
                         "the seed's external id does not point at the row that was there")

    def test_running_the_adoption_twice_changes_nothing(self):
        """A migration re-run by hand, and a database that never had a typed row."""
        typed = self._forget_the_seeded_cairo()
        self._run_the_adoption_migration()

        self._run_the_adoption_migration()

        self.assertEqual(self.env.ref('ar_travel.gov_cairo'), typed)
        self.assertEqual(len(self.Tariff.with_context(active_test=False).search(
            [('name', '=', 'القاهرة')])), 1, "a second Cairo appeared")
        self.assertEqual(typed.tariff, 45.0)

    def test_the_adoption_leaves_a_database_that_never_had_one_alone(self):
        """A fresh install seeds Cairo like the rest, so there is nothing to adopt and the
        migration must not invent anything."""
        before = self.env.ref('ar_travel.gov_cairo')

        self._run_the_adoption_migration()

        self.assertEqual(self.env.ref('ar_travel.gov_cairo'), before)
        self.assertEqual(len(self.Tariff.with_context(active_test=False).search(
            [('name', '=', 'القاهرة')])), 1)

    # ------------------------------------------------------------------ the mark and the fare

    def test_a_fare_of_zero_is_still_refused_on_an_ordinary_row(self):
        with self.assertRaises(ValidationError):
            self.Tariff.create({
                'name': "Nowhere", 'tariff': 0.0, 'effective_date': date(2026, 1, 1)})

    def test_a_marked_row_cannot_carry_a_fare_at_the_same_time(self):
        """Both halves of one decision. A row that is awaiting a fare and quoting one is a state
        nobody can read correctly."""
        with self.assertRaises(ValidationError):
            self.Tariff.create({
                'name': "Half decided", 'tariff': 50.0, 'tariff_unknown': True,
                'effective_date': date(2026, 1, 1)})

    # ------------------------------------------------------------------ what it costs a request

    def test_submitting_a_trip_to_an_unpriced_governorate_is_refused(self):
        governorate = self.Tariff.search([('tariff_unknown', '=', True)], limit=1)
        request = self._request(governorate)

        with self.assertRaises(UserError) as caught:
            request.action_submit()

        message = str(caught.exception)
        self.assertIn(governorate.name, message, "the message does not say which governorate")
        self.assertIn("has not been approved yet", message)
        self.assertEqual(request.state, 'draft')

    def test_the_same_trip_goes_through_once_hr_enters_the_fare(self):
        governorate = self.Tariff.search([('tariff_unknown', '=', True)], limit=1)
        governorate.write({'tariff': 75.0, 'tariff_unknown': False})
        request = self._request(governorate)

        request.action_submit()

        self.assertEqual(request.state, 'submitted')
        self.assertFalse(request.tariff_missing)
        self.assertGreater(request.travel_allowance, 0)

    def test_a_fare_that_has_not_started_yet_reads_differently(self):
        """Two different jobs for whoever reads it, and the message has to say which.

        A governorate awaiting HR needs its figure entered. A governorate whose only fare starts
        after the trip -- HR raised it from next month, and nothing covers this journey -- needs a
        row that reaches back. Telling the second one to "ask HR to add that governorate" sends
        the reader looking for something that is plainly already there.
        """
        governorate = self.Tariff.search([('tariff_unknown', '=', True)], limit=1)
        governorate.write({
            'tariff': 60.0, 'tariff_unknown': False, 'effective_date': date(2026, 12, 1)})
        request = self._request(governorate)

        with self.assertRaises(UserError) as caught:
            request.action_submit()

        self.assertIn("no approved tariff on file", str(caught.exception))
