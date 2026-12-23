from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models


class RetailForeignDocument(models.Model):
    """Immigration paperwork tracked for a foreign worker.

    Odoo carries a single work permit and a single visa directly on hr.employee, but it has no
    notion of a residence permit or an embassy letter, no way to hold more than one of each, and
    no way to follow a document while it is still being obtained. Those flat fields are hidden by
    this module so that every immigration document lives here and nowhere else.
    """
    _name = 'retail.foreign.document'
    _description = "Foreign Worker Document"
    _order = 'expiry_date, id'

    employee_id = fields.Many2one(
        'hr.employee',
        string="Employee",
        required=True,
        ondelete='cascade',
        index=True,
    )
    doc_type = fields.Selection(
        selection=[
            ('work_permit', "Work Permit"),
            ('residence', "Residence Permit"),
            ('visa', "Visa"),
            ('embassy_letter', "Embassy Letter"),
        ],
        string="Document Type",
        required=True,
    )
    status = fields.Selection(
        selection=[
            ('request', "Requested"),
            ('in_progress', "In Progress"),
            ('completed', "Completed"),
        ],
        string="Status",
        required=True,
        default='request',
    )
    # Left optional on purpose: a document that is still being requested has no expiry date yet.
    expiry_date = fields.Date(string="Expiry Date")
    # Replaces hr's has_work_permit upload, which this module hides along with the rest of the
    # duplicated Visa & Work Permit group.
    document_file = fields.Binary(string="Scan")
    document_filename = fields.Char(string="Scan Filename")
    expiry_activity_scheduled = fields.Boolean(
        default=False,
        copy=False,
        help="Raised once a reminder has been scheduled, so the daily job does not repeat it.",
    )

    @api.depends('doc_type', 'employee_id.name')
    def _compute_display_name(self):
        labels = dict(self._fields['doc_type'].selection)
        for document in self:
            label = labels.get(document.doc_type, "")
            employee_name = document.employee_id.name
            document.display_name = f"{label} - {employee_name}" if employee_name else label

    def write(self, vals):
        # A new expiry date is a new deadline, so the document earns a fresh reminder.
        if 'expiry_date' in vals:
            vals.setdefault('expiry_activity_scheduled', False)
        return super().write(vals)

    @api.model
    def _cron_notify_expiring_documents(self):
        """Warn HR before any foreign worker document lapses.

        hr ships a comparable job, but it reads work_permit_expiration_date only and matches the
        notice date exactly, so a day the job does not run means that permit is never flagged.
        This one covers all four document types and matches a window rather than a single date,
        with a flag per document so a missed run still produces exactly one reminder.
        """
        # Cairo's day, not the server's: from midnight to three the server is still on yesterday.
        today = fields.Date.context_today(self)
        labels = dict(self._fields['doc_type'].selection)

        for company in self.env['res.company'].search([]):
            horizon = today + relativedelta(days=company.work_permit_expiration_notice_period)
            documents = self.search([
                ('expiry_date', '!=', False),
                ('expiry_date', '<=', horizon),
                ('expiry_activity_scheduled', '=', False),
                ('employee_id.company_id', '=', company.id),
            ])
            for document in documents:
                employee = document.employee_id
                values = {
                    'document': labels.get(document.doc_type, ""),
                    'employee': employee.name,
                    'date': fields.Date.to_string(document.expiry_date),
                }
                if document.expiry_date < today:
                    summary = _("The %(document)s of %(employee)s expired on %(date)s.", **values)
                else:
                    summary = _("The %(document)s of %(employee)s expires on %(date)s.", **values)
                employee.with_context(mail_activity_quick_update=True).activity_schedule(
                    'mail.mail_activity_data_todo',
                    document.expiry_date,
                    summary,
                    user_id=employee.hr_responsible_id.id or self.env.uid,
                )
            documents.expiry_activity_scheduled = True

        return True
