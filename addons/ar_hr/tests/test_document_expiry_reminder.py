from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestDocumentExpiryReminder(RetailHrCase):
    """A stored expiry date nobody is warned about is worse than none at all.

    hr only ever watches work_permit_expiration_date; this job covers all four document types.
    """

    def setUp(self):
        super().setUp()
        self.employee = self._create_employee(is_foreign_worker=True)
        self.notice_period = self.env.company.work_permit_expiration_notice_period

    def _create_document(self, days_until_expiry, doc_type='residence'):
        return self.env['retail.foreign.document'].create({
            'employee_id': self.employee.id,
            'doc_type': doc_type,
            'expiry_date': fields.Date.today() + timedelta(days=days_until_expiry),
        })

    def _run_cron(self):
        self.env['retail.foreign.document']._cron_notify_expiring_documents()
        self.env.flush_all()

    def _activity_count(self):
        return len(self.employee.activity_ids)

    def test_document_expiring_inside_the_notice_period_is_reported(self):
        self._create_document(self.notice_period - 30)
        self._run_cron()
        self.assertEqual(self._activity_count(), 1)

    def test_document_expiring_beyond_the_notice_period_is_left_alone(self):
        self._create_document(self.notice_period + 30)
        self._run_cron()
        self.assertEqual(self._activity_count(), 0)

    def test_already_expired_document_is_reported(self):
        """Imported history can arrive already lapsed, and that is the most urgent case of all."""
        self._create_document(-10)
        self._run_cron()
        self.assertEqual(self._activity_count(), 1)

    def test_document_without_expiry_date_is_left_alone(self):
        self.env['retail.foreign.document'].create({
            'employee_id': self.employee.id,
            'doc_type': 'visa',
        })
        self._run_cron()
        self.assertEqual(self._activity_count(), 0)

    def test_every_document_type_is_covered(self):
        """The reason for replacing hr's job: it watches the work permit and nothing else."""
        for doc_type in ('work_permit', 'residence', 'visa', 'embassy_letter'):
            with self.subTest(doc_type=doc_type):
                employee = self._create_employee(is_foreign_worker=True)
                self.env['retail.foreign.document'].create({
                    'employee_id': employee.id,
                    'doc_type': doc_type,
                    'expiry_date': fields.Date.today() + timedelta(days=self.notice_period - 30),
                })
                self.env['retail.foreign.document']._cron_notify_expiring_documents()
                self.env.flush_all()
                self.assertEqual(len(employee.activity_ids), 1)

    def test_running_the_job_twice_does_not_nag(self):
        self._create_document(self.notice_period - 30)
        self._run_cron()
        self._run_cron()
        self.assertEqual(self._activity_count(), 1)

    def test_a_renewed_document_earns_a_fresh_reminder(self):
        document = self._create_document(self.notice_period - 30)
        self._run_cron()

        document.expiry_date = fields.Date.today() + timedelta(days=self.notice_period - 10)
        self.env.flush_all()
        self.assertFalse(document.expiry_activity_scheduled)

        self._run_cron()
        self.assertEqual(self._activity_count(), 2)

    def test_reminder_is_due_on_the_expiry_date(self):
        document = self._create_document(self.notice_period - 30)
        self._run_cron()
        self.assertEqual(self.employee.activity_ids.date_deadline, document.expiry_date)

    def test_reminder_names_the_document_and_the_employee(self):
        self._create_document(self.notice_period - 30, doc_type='residence')
        self._run_cron()
        summary = self.employee.activity_ids.summary
        self.assertIn("Residence Permit", summary)
        self.assertIn(self.employee.name, summary)
