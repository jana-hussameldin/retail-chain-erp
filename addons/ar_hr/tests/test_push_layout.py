"""Every phone notification is laid out for a phone -- not only the reminders: the roster, terminals, violations and Odoo's own messages
were still Odoo's e-mail text, a list on one line with *bold* and the link's words appended."""
from markupsafe import Markup

from odoo.tests import TransactionCase, tagged

from odoo.addons.ar_hr.models.mail_thread import push_text


@tagged('post_install', '-at_install')
class TestPushLayout(TransactionCase):

    BODY = ('<p>Not arrived yet:</p><ul><li>Ahmed <b>08:00</b></li><li>Omar <b>09:00</b></li>'
            '</ul><p><a href="/odoo/action-12">Open my tasks</a></p>')

    def test_one_line_per_item_and_no_decoration(self):
        self.assertEqual(push_text(self.BODY).splitlines(), [
            "Not arrived yet:", "• Ahmed 08:00", "• Omar 09:00", "Open my tasks"])
        self.assertNotIn('*', push_text(self.BODY))

    def test_a_message_on_any_record_reaches_the_phone_that_way(self):
        partner = self.env['res.partner'].create({'name': "Push Layout"})
        message = partner.message_post(body=Markup(self.BODY), message_type='comment',
                                       subtype_xmlid='mail.mt_comment')

        payload = partner._notify_by_web_push_prepare_payload(message)

        self.assertEqual(payload['options']['body'].splitlines()[1], "• Ahmed 08:00")

    def test_empty_and_plain_bodies(self):
        self.assertEqual(push_text(''), '')
        self.assertEqual(push_text('<p>One   line</p>'), "One line")
