"""The jobs site found on Google.

Each published job carries Google's JobPosting data, so it can be listed in Google's jobs box
above the results: the title, what the job is, the company, where it is and since when, and that
the application is made on this site. The words are Arabic, as the site is.
"""
import json
import re
from datetime import timedelta

from markupsafe import Markup

from odoo import fields, models
from odoo.http import request
from odoo.tools import html2plaintext

COMPANY = "نخيل ماركت"
CITY = "القاهرة"  # القاهرة
# Google drops a posting past its validThrough; a job still open is said to run this long from today.
VALID_DAYS = 60


def _json_ld(data):
    """JSON for a <script> tag: «</» never closes the tag early."""
    return Markup(json.dumps(data, ensure_ascii=False).replace('</', '<\\/'))


class HrJobSeo(models.Model):
    _inherit = 'hr.job'

    def _retail_seo_title(self):
        self.ensure_one()
        return "وظيفة %s في %s - %s" % (self.name, COMPANY, CITY)

    def _retail_seo_description(self):
        self.ensure_one()
        text = re.sub(r'\s+', ' ', html2plaintext(self.description or '')).strip()
        lead = 'مطلوب %s في %s، %s. قدّم عبر الإنترنت في دقيقة.' % (self.name, COMPANY, CITY)
        return (lead + (' ' + text if text else ''))[:300]

    def _default_website_meta(self):
        meta = super()._default_website_meta()
        title, description = self._retail_seo_title(), self._retail_seo_description()
        meta['default_opengraph'].update({'og:title': title, 'og:description': description})
        meta['default_twitter'].update({'twitter:title': title, 'twitter:description': description})
        meta['default_meta_description'] = description
        return meta

    def _retail_job_posting(self):
        """Google's JobPosting for this job, as the text of a <script type="application/ld+json">."""
        self.ensure_one()
        job = self.sudo()
        company = job.company_id or self.env.company
        address = job.address_id or company.partner_id
        base = request.httprequest.url_root.rstrip('/') if request else ''
        today = fields.Date.context_today(self)
        posted = job.published_date or (job.create_date and job.create_date.date()) or today
        description = job.description or job.website_description or ''
        data = {
            '@context': 'https://schema.org/',
            '@type': 'JobPosting',
            'title': job.name,
            'description': str(description) or self._retail_seo_description(),
            'identifier': {'@type': 'PropertyValue', 'name': COMPANY, 'value': str(job.id)},
            'datePosted': fields.Date.to_string(posted),
            'validThrough': fields.Date.to_string(today + timedelta(days=VALID_DAYS)),
            'employmentType': 'FULL_TIME',
            'directApply': True,
            'hiringOrganization': {
                '@type': 'Organization', 'name': COMPANY, 'sameAs': base or None,
                'logo': (base + '/web/image/res.company/%s/logo' % company.id) if base else None,
            },
            'jobLocation': {
                '@type': 'Place',
                'address': {
                    '@type': 'PostalAddress',
                    'streetAddress': address.street or None,
                    'addressLocality': address.city or CITY,
                    'addressRegion': (address.state_id.name if address.state_id else None) or CITY,
                    'addressCountry': 'EG',
                },
            },
        }
        if job.no_of_recruitment:
            data['totalJobOpenings'] = job.no_of_recruitment

        def clean(value):
            if isinstance(value, dict):
                return {k: clean(v) for k, v in value.items() if v not in (None, '', False)}
            return value
        return _json_ld(clean(data))

    @staticmethod
    def _retail_jobs_index_meta():
        """The jobs list's title and description, what a search for «وظائف» shows."""
        return {
            'title': "وظائف %s - %s" % (COMPANY, CITY),
            'description': "وظائف خالية في %s في %s: كاشير، أمين مخزن، عمال، "
                           'وأكثر. اختر الوظيفة وقدّم عبر الإنترنت، وتابع طلبك بالرقم.' % (COMPANY, CITY),
        }
