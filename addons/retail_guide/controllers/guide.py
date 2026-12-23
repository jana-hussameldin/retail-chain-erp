"""The HR team's handbook, served from the system itself.

It lived as a shared link outside the company, which made it the one piece of HR documentation
nobody could reach from the screen it describes and anybody with the address could read. Here it
is a page of hr.example.com behind the same sign-in as everything else, opened by the "i" in
the top bar.

Read-only and behind a group: it names every deduction rule, the approval map and the tax and
insurance rates, so it is for the people who apply them and for management, not for every
employee with a login.
"""
from odoo import http
from odoo.http import request

# HR applies what the page describes; the three management roles are in its tables by name.
READER_GROUPS = (
    'hr.group_hr_user',
    'ar_hr.group_ceo',
    'ar_hr.group_operations_manager',
    'ar_hr.group_executive_viewer',
)


class RetailGuide(http.Controller):

    @http.route('/retail/guide', type='http', auth='user', sitemap=False)
    def guide(self, **kwargs):
        user = request.env.user
        # 404 rather than a refusal: an employee who lands here by guessing learns nothing about
        # what does or does not exist at the address. The «i» in the top bar sends the roles below
        # here and everybody else to /welcome/me, their own page; a guess lands on this check.
        if not user._retail_handbook_reader():
            raise request.not_found()
        response = request.render('retail_guide.guide_page', {
            # The page carries its own palette, and ar_theme's switch is what people expect to
            # follow. Without this the handbook opens white for somebody reading the system dark.
            'rc_theme': 'dark' if request.cookies.get('color_scheme') == 'dark' else None,
        })
        response.headers['X-Robots-Tag'] = 'noindex, nofollow'
        return response
