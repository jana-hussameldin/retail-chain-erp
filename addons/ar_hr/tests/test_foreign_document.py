from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestForeignDocument(RetailHrCase):

    def _create_foreign_worker(self, **values):
        return self._create_employee(is_foreign_worker=True, **values)

    def test_documents_attach_to_an_employee(self):
        employee = self._create_foreign_worker()
        document = self.env['retail.foreign.document'].create({
            'employee_id': employee.id,
            'doc_type': 'residence',
        })
        self.assertEqual(employee.foreign_document_ids, document)

    def test_a_worker_can_hold_several_documents(self):
        """The whole point of a One2many: Odoo's flat fields hold one permit and one visa only."""
        employee = self._create_foreign_worker()
        self.env['retail.foreign.document'].create([
            {'employee_id': employee.id, 'doc_type': doc_type}
            for doc_type in ('work_permit', 'residence', 'visa', 'embassy_letter')
        ])
        self.assertEqual(len(employee.foreign_document_ids), 4)

    def test_a_document_starts_as_requested(self):
        employee = self._create_foreign_worker()
        document = self.env['retail.foreign.document'].create({
            'employee_id': employee.id,
            'doc_type': 'visa',
        })
        self.assertEqual(document.status, 'request')

    def test_status_moves_through_the_workflow(self):
        employee = self._create_foreign_worker()
        document = self.env['retail.foreign.document'].create({
            'employee_id': employee.id,
            'doc_type': 'work_permit',
        })
        for status in ('in_progress', 'completed'):
            document.status = status
            self.env.flush_all()
            self.assertEqual(document.status, status)

    def test_expiry_date_is_optional_while_the_document_is_requested(self):
        employee = self._create_foreign_worker()
        document = self.env['retail.foreign.document'].create({
            'employee_id': employee.id,
            'doc_type': 'residence',
        })
        self.assertFalse(document.expiry_date)

    def test_documents_are_ordered_by_expiry(self):
        """HR reads this list to know what lapses first."""
        employee = self._create_foreign_worker()
        self.env['retail.foreign.document'].create([
            {'employee_id': employee.id, 'doc_type': 'visa', 'expiry_date': '2027-06-01'},
            {'employee_id': employee.id, 'doc_type': 'residence', 'expiry_date': '2027-01-15'},
        ])
        self.assertEqual(employee.foreign_document_ids.mapped('doc_type'), ['residence', 'visa'])

    def test_documents_are_removed_with_the_employee(self):
        employee = self._create_foreign_worker()
        document = self.env['retail.foreign.document'].create({
            'employee_id': employee.id,
            'doc_type': 'visa',
        })
        employee.unlink()
        self.assertFalse(document.exists())

    def test_display_name_names_the_document_and_its_holder(self):
        employee = self._create_foreign_worker(name="Kwame Mensah")
        document = self.env['retail.foreign.document'].create({
            'employee_id': employee.id,
            'doc_type': 'embassy_letter',
        })
        self.assertEqual(document.display_name, "Embassy Letter - Kwame Mensah")
