from odoo.tests import TransactionCase, tagged

from odoo.addons.ar_recruitment.models.website_jobs_site import STOCK_IMAGE


@tagged('post_install', '-at_install')
class TestJobsSiteDescription(TransactionCase):
    """Every upgrade replaces Odoo's sample job page, and only that."""

    def _stock(self):
        return self.env['ir.qweb']._render('website_hr_recruitment.default_website_description')

    def test_the_odoo_sample_is_replaced(self):
        job = self.env['hr.job'].create({'name': "Jobs Site Sample", 'website_description': self._stock()})
        self.assertIn(STOCK_IMAGE, job.website_description)

        self.env['website']._retail_setup_jobs_site()

        self.assertNotIn(STOCK_IMAGE, job.website_description)

    def test_a_page_hr_rewrote_around_a_stock_photo_is_left_alone(self):
        written = '<p>كاشير خبرة سنتين</p><img src="%s1.jpg"/>' % STOCK_IMAGE
        job = self.env['hr.job'].create({'name': "Jobs Site Written", 'website_description': written})
        before = job.website_description

        self.env['website']._retail_setup_jobs_site()

        self.assertEqual(job.website_description, before)


@tagged('post_install', '-at_install')
class TestJobsSiteChrome(TransactionCase):

    def test_a_website_copy_of_the_sign_in_link_is_switched_off_too(self):
        website = self.env['website'].search([], limit=1)
        generic = self.env.ref('portal.user_sign_in')
        copy = generic.with_context(active_test=False).copy(
            {'website_id': website.id, 'key': generic.key, 'active': True})

        self.env['website']._retail_setup_jobs_site()

        self.assertFalse(copy.active)
