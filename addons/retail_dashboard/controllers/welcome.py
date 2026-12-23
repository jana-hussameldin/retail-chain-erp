import logging
from urllib.parse import urlencode

from odoo import http
from odoo.http import request

from ..models.welcome_profile import PERMISSIONS

_logger = logging.getLogger(__name__)

# Where each card on the page leads. Opened before signing in, Odoo takes the person through the
# sign-in page and back here.
LINKS = {
    'board': '/odoo/action-retail_dashboard.action_retail_dashboard',
    'analytics': '/odoo/action-retail_attendance_analytics.action_analytics_commitment',
    'discuss': '/odoo/discuss',
    'tasks': '/odoo/action-ar_hr.action_retail_assigned_task',
    'my_tasks': '/odoo/action-retail_dashboard.action_branch_home',
    'payslips_gm': '/odoo/action-ar_payroll.action_payslip_gm_pending',
    'wage_changes': '/odoo/action-ar_payroll.action_retail_wage_change',
    'settlements': '/odoo/action-ar_payroll.action_retail_final_settlement',
    'expenses': '/odoo/action-ar_expense_approval.action_expense_approval',
    'overtime': '/odoo/action-ar_attendance.action_overtime_approvals',
    'rosters': '/odoo/action-ar_attendance.action_shift_entry',
    'roster_wizard': '/odoo/action-ar_attendance.action_shift_entry',
    'late_rosters': '/odoo/action-retail_dashboard.action_late_roster_branches',
    'silent_terminals': '/odoo/action-ar_attendance.action_silent_terminals',
    'forgotten': '/odoo/action-ar_attendance.action_attendance_day_forgotten',
    'absences': '/odoo/action-ar_leave.action_absence_review',
    'charges': '/odoo/action-ar_payroll.action_salary_charge',
    'permissions': '/odoo/action-ar_attendance.action_attendance_permission',
    'payroll_runs': '/odoo/action-payroll.hr_payslip_run_action',
    'attendance_report': '/odoo/action-ar_attendance.action_attendance_report',
    'branch_today': '/odoo/action-ar_attendance.action_attendance_today',
    'staffing': '/odoo/action-ar_recruitment.action_staffing_request',
    'my_permissions': '/odoo/action-ar_attendance.action_my_attendance_permission',
    'my_errands': '/odoo/action-ar_attendance.action_my_attendance_mission',
    'my_leaves': '/odoo/action-hr_holidays.hr_leave_action_my',
    'payslips': '/odoo/action-payroll.hr_payslip_action',
    'brief': '/odoo/action-retail_insights.action_daily_brief_latest',
    'smart_sales': '/odoo/action-retail_smart_sales.action_smart_sales_owner',
    'reports': '/odoo/action-retail_reports.action_reports_home',
}


def _retail_as(user, url):
    """`url` opened as `user`. A phone already signed in as somebody else opened that person's
    account from this page: their session
    is closed first, and the sign-in page then asks for this account."""
    login = '/web/login?' + urlencode({'login': user.login, 'redirect': url})
    if request.session.uid == user.id:
        return url
    if request.session.uid:
        return '/web/session/logout?' + urlencode({'redirect': login})
    return login


class RetailWelcome(http.Controller):

    @http.route('/welcome/me', type='http', auth='user', website=True, sitemap=False)
    def welcome_me(self, **kwargs):
        # The same page from inside the system («دليلي» in the user menu): no token, because the
        # session already says who is asking.
        user = request.env.user
        if user.share:
            raise request.not_found()
        return self._retail_render_welcome(user.sudo(), signed_in=True)

    @http.route('/welcome/<string:token>', type='http', auth='public', website=True,
                sitemap=False)
    def welcome(self, token, **kwargs):
        # One 404 for an empty, unknown or retired token, and for a user since archived or made a
        # portal user: a different answer would tell somebody guessing that a token once existed.
        user = request.env['res.users'].sudo().search([
            ('retail_welcome_token', '=', token),
            ('share', '=', False),
        ], limit=1) if token else None
        if not user:
            raise request.not_found()
        return self._retail_render_welcome(user, signed_in=False)

    def _retail_render_welcome(self, user, signed_in):
        name, title = user._retail_welcome_identity()
        role = user._retail_welcome_role()
        response = request.render('retail_dashboard.welcome_page', {
            'rc_user': user,
            'rc_name': name,
            'rc_title': title,
            'rc_role': role,
            'rc_permissions': PERMISSIONS[role],
            # HR works from a computer and the phone app is barred for it, so its page offers no
            # installation.
            'rc_desktop_only': role == 'hr',
            'rc_signed_in': signed_in,
            'rc_today': self._retail_today(user) if signed_in and role == 'owner' else None,
            'rc_smart_sales': user._retail_opens_smart_sales(),
            'rc_login_url': _retail_as(user, '/odoo'),
            'rc_logo_url': '/web/binary/company_logo?company=%d' % user.company_id.id,
            'rc_links': LINKS if signed_in else {key: _retail_as(user, url) for key, url in LINKS.items()},
        })
        # A personal page: not kept by a shared cache, not indexed, not sent onwards as a referrer.
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Robots-Tag'] = 'noindex, nofollow'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    def _retail_today(self, user):
        """Today's present and late over every branch, as the board's branch cards count them --
        read as the owner himself, so it is never more than his board shows."""
        try:
            # Every company he may read: the website request carries only its own, which leaves
            # every branch -- each its own company -- out of the count.
            cards = request.env['retail.dashboard'].with_user(user).with_context(
                allowed_company_ids=user.company_ids.ids)._branch_state()
        except Exception:  # noqa: BLE001 -- a figure missing is no reason to lose the page
            _logger.exception("Welcome page: today's figures could not be read for %s.", user.login)
            return None
        if not cards:
            return None
        return {'present': sum(card.get('present') or 0 for card in cards),
                'late': sum(card.get('late') or 0 for card in cards),
                'branches': len(cards)}
