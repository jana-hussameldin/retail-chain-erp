"""The owner and the CCO read every figure anywhere: no screen of theirs
says "not available to you"."""
from odoo.tests import TransactionCase, new_test_user, tagged

MODELS = (
    'hr.employee', 'hr.version', 'hr.leave', 'hr.attendance', 'hr.applicant', 'hr.job',
    'hr.payslip', 'retail.absence.review', 'retail.applicant.evaluation',
    'retail.attendance.day', 'retail.attendance.today', 'retail.attendance.punch',
    'retail.attendance.month.close', 'retail.attendance.permission',
    'retail.attendance.mission', 'retail.biometric.device',
    'retail.device.enrolment', 'retail.resignation', 'retail.salary.charge',
    'retail.shift.roster', 'retail.staffing.request',
    'retail.travel.allowance.request', 'retail.violation',
    'retail.final.settlement', 'retail.expense.approval', 'retail.wage.change',
)


@tagged('post_install', '-at_install')
class TestWatchOnlyReadsEverything(TransactionCase):

    def test_every_model_behind_a_figure_is_readable_and_unnarrowed(self):
        watcher = new_test_user(self.env, login='rc_reads_all',
                                groups='base.group_user,retail_dashboard.group_watch_only')
        companies = self.env['res.company'].search([])
        watcher.company_ids = companies
        # Somebody else's time off, so the question is asked of a row even on an empty database:
        # with none, hr.leave read as complete while it hid every request but one's own.
        other = self.env['hr.employee'].create({'name': "Watched Leave Taker",
                                                'private_phone': '01012345678'})
        self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create({
            'employee_id': other.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_unpaid').id,
            'retail_unpaid_reason': 'personal',
            'request_date_from': '2026-09-07', 'request_date_to': '2026-09-07',
            'state': 'confirm'})
        unreadable, narrowed = [], []
        for name in MODELS:
            if name not in self.env:
                continue
            Model = self.env[name].with_user(watcher).with_context(
                allowed_company_ids=companies.ids)
            if not Model.has_access('read'):
                unreadable.append(name)
                continue
            everything = self.env[name].with_context(active_test=False).search_count([])
            if Model.with_context(active_test=False).search_count([]) != everything:
                narrowed.append(name)
        self.assertFalse(unreadable, "watch-only cannot read: %s" % unreadable)
        self.assertFalse(narrowed, "watch-only sees only part of: %s" % narrowed)
