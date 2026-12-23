"""The jobs website is the jobs and nothing else.

The settings a view cannot carry: the site's name and logo, Arabic as its only language (no
language switch), the jobs page as its home, a menu holding only the jobs, and the stock pages a
template site ships (contact us) taken offline. Applied on every upgrade, so a demo menu or page
that a future Odoo update brings back is taken away again.
"""
import logging

import werkzeug.exceptions

from odoo import api, fields, models
from odoo.http import request

_logger = logging.getLogger(__name__)

SITE_NAME = "نخيل ماركت - الوظائف"  # نخيل ماركت - الوظائف
JOBS_LABEL = "الوظائف"  # الوظائف
STOCK_IMAGE = '/website_hr_recruitment/static/src/img/job_image_'
HIDDEN_VIEWS = ('portal.user_sign_in', 'website.footer_custom',
                'website_hr_recruitment.job_right_side_bar')


# The pages a visitor who is not signed in may open: the jobs, the application form, and the sign-in
# a member of staff types by hand. Matched on the route, not the address, so a language prefix in
# front of it changes nothing.
PUBLIC_ROUTE_PREFIXES = ('/jobs', '/web/login', '/robots.txt',
                         '/sitemap.xml', '/favicon.ico', '/website/lang/',
                         # What those pages fetch as they load. Sent to the jobs instead, the
                         # sign-in page read the jobs page as its translations, failed, and never
                         # showed its form: nobody could sign in.
                         '/website/translations', '/web/webclient/',
                         # Closed by ar_attendance with a plain 404, the same for every token;
                         # a redirect would answer differently from a page that is not there.
                         '/hr_attendance/',
                         # The printed sheet's personal welcome page; it answers 404 by itself.
                         '/welcome/')


def _squeeze(html):
    return ''.join(str(html or '').split())


def _route_path():
    """The address of the current request without its language prefix (/ar/jobs is /jobs)."""
    path = request.httprequest.path
    lang = getattr(request, 'lang', None)
    prefix = '/%s/' % lang.url_code if lang else None
    if prefix and path.startswith(prefix):
        path = path[len(prefix) - 1:]
    return path


class Website(models.Model):
    _inherit = 'website'

    @api.model
    def _retail_head_office_address(self):
        """The Administration's address as HR keeps it on the department: where interviews are."""
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        return (head_office.sudo().branch_address or '').strip() if head_office else ''

    @api.model
    def _retail_head_office_location(self):
        """Its map link, as HR keeps it on the same department."""
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        return (head_office.sudo().branch_location_url or '').strip() if head_office else ''

    @api.model
    def _retail_candidate_view(self):
        """Whether the page is drawn as a candidate sees it: no header, no copyright, no way into
        the system. Always for a visitor; for staff too on the jobs pages,
        since the jobs link is what they open to check what a candidate gets. Not inside the
        Website app's frame, which is where the site is edited and needs its header."""
        if not request or request.env.user._is_public():
            return True
        return _route_path().startswith('/jobs') \
            and request.httprequest.headers.get('Sec-Fetch-Dest') != 'iframe'

    @api.model
    def _retail_setup_jobs_site(self):
        Lang = self.env['res.lang'].with_context(active_test=False)
        arabic = Lang.search([('code', '=', 'ar_001')], limit=1)
        for website in self.sudo().search([]):
            values = {'name': SITE_NAME, 'homepage_url': '/jobs'}
            if website.company_id.logo:
                values['logo'] = website.company_id.logo
            if arabic and arabic.active:
                values.update({'language_ids': [(6, 0, arabic.ids)],
                               'default_lang_id': arabic.id})
            for social in ('social_facebook', 'social_twitter', 'social_linkedin',
                           'social_instagram', 'social_youtube', 'social_github', 'social_tiktok'):
                if social in website._fields:
                    values[social] = False
            website.write(values)

            # The menu: the jobs, and only the jobs.
            root = website.menu_id
            for menu in root.child_id:
                if (menu.url or '').rstrip('/') == '/jobs':
                    menu.name = JOBS_LABEL
                else:
                    menu.unlink()
            if not root.child_id.filtered(lambda m: (m.url or '').rstrip('/') == '/jobs'):
                self.env['website.menu'].create({'name': JOBS_LABEL, 'url': '/jobs',
                                                 'parent_id': root.id, 'website_id': website.id})

            # The template pages a candidate could reach by address.
            self.env['website.page'].sudo().search([
                ('website_id', 'in', (False, website.id)), ('url', 'in', ('/contactus',)),
            ]).write({'is_published': False})

        # views/website_jobs_site.xml switches off the generic "Sign in" and stock footer, but the
        # website editor answers any edit of the header or footer with a copy of its own for that
        # website, and the copy stays on. Switched off here too, on every upgrade.
        self.env['ir.ui.view'].sudo().with_context(active_test=False).search([
            ('key', 'in', HIDDEN_VIEWS), ('website_id', '!=', False), ('active', '=', True),
        ]).write({'active': False})

        # Job pages still carrying Odoo's sample description (stock photographs of other people's
        # offices) get a plain one; a description HR has written is left alone -- including one
        # HR rewrote around a stock photo it kept, so only Odoo's sample word for word goes.
        stock = self.env['hr.job']._fields['website_description'].convert_to_cache(
            self.env['ir.qweb']._render('website_hr_recruitment.default_website_description',
                                        raise_if_not_found=False), self.env['hr.job'])
        Job = self.env['hr.job'].sudo().with_context(active_test=False)
        for job in Job.search([('website_description', 'ilike', STOCK_IMAGE)]):
            if _squeeze(job.website_description) == _squeeze(stock):
                job.website_description = self.env['ir.qweb']._render(
                    'ar_recruitment.jobs_site_default_description', {'job': job})
        _logger.info("retail: the jobs website is set up")


class HrJobSiteDescription(models.Model):
    _inherit = 'hr.job'

    # A new job page starts from Retail Chain's own description, not Odoo's sample with stock
    # photographs (the field's default is bound to the original method, so it is set here).
    website_description = fields.Html(default=lambda self: self.env['ir.qweb']._render(
        'ar_recruitment.jobs_site_default_description', {'job': self.browse()},
        raise_if_not_found=False))


class IrHttp(models.AbstractModel):
    """A visitor who is not signed in is sent to the jobs from any other page of the website.

    The jobs link is public and goes to people who are not staff. From it, the home page, the
    contact page or the shop each led somewhere into the system. Staff keep /web/login, typed by
    hand; it is not linked from anywhere a candidate sees.
    """
    _inherit = 'ir.http'

    @classmethod
    def _retail_outside_the_jobs(cls, path):
        return (getattr(request, 'is_frontend', False)
                and request.env.user._is_public()
                and not path.startswith(PUBLIC_ROUTE_PREFIXES))

    @classmethod
    def _pre_dispatch(cls, rule, arguments):
        super()._pre_dispatch(rule, arguments)
        # The bare domain is the system: it sent everybody to the jobs, where there is no way in.
        # Staff land in the system, a visitor on the sign-in page; the jobs keep their own link,
        # /jobs. Not inside a frame, though: the Website app shows the site in one, starting from
        # '/', and the system loaded in its place broke the editor. There the home page is served,
        # which is the jobs.
        if rule.rule == '/' and getattr(request, 'is_frontend', False) \
                and request.httprequest.headers.get('Sec-Fetch-Dest') != 'iframe':
            werkzeug.exceptions.abort(request.redirect('/odoo', code=303))
        if rule.endpoint.routing.get('type') == 'http' and cls._retail_outside_the_jobs(rule.rule):
            werkzeug.exceptions.abort(request.redirect('/jobs', code=303))

    @classmethod
    def _serve_page(cls):
        # A website page has no route of its own: it is found by its address once every route
        # has missed, so it is caught here rather than above. A route that answered 404 lands
        # here too, which is why the address is checked against the same exemptions.
        path = _route_path()
        if request.env.user._is_public() and not path.startswith(PUBLIC_ROUTE_PREFIXES):
            return request.redirect('/jobs', code=303)
        return super()._serve_page()
