from odoo import _, api, fields, models


class RetailNewHireAttendance(models.TransientModel):
    """«حضور يدوي لموظف جديد»: the «New» on the attendance days.

    A new employee works their first days before their fingerprint is on the terminal, and those
    days would read as absences. HR enters them here, for somebody hired in the last three days
    only, and the record says so. The rules are hr.attendance._retail_record_new_hire's; this
    is the dialog in front of them."""
    _name = 'retail.new.hire.attendance'
    _description = 'Attendance Entered by Hand for a New Employee'

    employee_id = fields.Many2one(
        'hr.employee', string="Employee", required=True,
        domain=lambda self: self.env['hr.attendance']._retail_new_hire_domain(),
        help="Only employees hired in the last three days, by the hire date on their file.")
    hire_date = fields.Date(related='employee_id.hire_date', string="Hire Date")
    check_in = fields.Datetime(string="Came at", required=True)
    check_out = fields.Datetime(string="Left when", required=True)
    in_training = fields.Boolean(
        string="Is this a new employee in training?",
        help="Attendance is entered by hand for a new employee in training only.")
    reason = fields.Text(
        string="Reason", required=True,
        default=lambda self: _("A new employee in training: their fingerprint is not on the "
                               "terminal yet."))

    def action_save(self):
        self.ensure_one()
        self.env['hr.attendance']._retail_record_new_hire(
            self.employee_id, self.check_in, self.check_out, self.reason, self.in_training)
        return {'type': 'ir.actions.act_window_close'}
