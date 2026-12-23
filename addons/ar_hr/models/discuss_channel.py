from odoo import models


class DiscussChannel(models.Model):
    """A chat names its notification after the sender, after mail.thread has laid it out (see
    mail_thread.py). A Retail Chain reminder's own title -- what it is and how many -- is put back
    on top of that."""
    _inherit = 'discuss.channel'

    def _notify_by_web_push_prepare_payload(self, message, msg_vals=False, force_record_name=False):
        payload = super()._notify_by_web_push_prepare_payload(
            message, msg_vals=msg_vals, force_record_name=force_record_name)
        push = self.env.context.get('retail_push')
        if push:
            payload['title'] = push['title']
        return payload
