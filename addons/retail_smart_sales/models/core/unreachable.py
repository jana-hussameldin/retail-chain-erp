"""When the sales data cannot be read: the screen shows a card of its own instead of the server's words (static/src), keeps
the figures it had with the time they were read, tries again on its own every few minutes, and
offers to tell the administrator. Telling is one chat message from OdooBot to every administrator,
with who asked and what is wrong, at most once in TELL_EVERY minutes however many ask."""
import logging
from datetime import timedelta

from markupsafe import Markup

from odoo import SUPERUSER_ID, api, fields, models

from .db import configured_dsn

_logger = logging.getLogger(__name__)

TOLD_PARAM = 'retail_smart_sales.unreachable_told'
TELL_EVERY = 30   # minutes


class RetailSmartSalesUnreachable(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    @api.model
    def report_unreachable(self):
        """«بلّغ الأدمن» on the card: True when the administrators were told now, False when they had
        been told within TELL_EVERY minutes."""
        self._check_reader()
        Params = self.env['ir.config_parameter'].sudo()
        now = fields.Datetime.now()
        last = Params.get_param(TOLD_PARAM)
        if last and now - fields.Datetime.to_datetime(last) < timedelta(minutes=TELL_EVERY):
            return False
        Params.set_param(TOLD_PARAM, fields.Datetime.to_string(now))
        self._tell_unreachable(self.env.user.name, bool(configured_dsn()))
        return True

    @api.model
    def _tell_unreachable(self, who, configured):
        Channel = self.env['discuss.channel'].with_user(SUPERUSER_ID)
        bot = self.env.ref('base.partner_root').id
        admins = self.env.ref('base.group_system').sudo().all_user_ids.filtered(
            lambda user: user.active and not user.share and user.id != SUPERUSER_ID)
        for user in admins:
            try:
                with self.env.cr.savepoint():
                    _ = self.with_context(lang=user.lang or 'ar_001').env._
                    why = _("the sales database does not answer; the server log says why") if configured else \
                        _("this server has no address for the sales data (retail_sales_dsn)")
                    body = Markup('<p>%s</p>') % _(
                        "%(who)s says the sales figures are not coming through: %(why)s. The screen tries "
                        "again on its own every few minutes.", who=who, why=why)
                    chat = Channel._get_or_create_chat([user.partner_id.id], pin=False)
                    chat.message_post(body=body, author_id=bot, message_type='comment',
                                      subtype_xmlid='mail.mt_comment')
            except Exception:  # noqa: BLE001 -- one administrator's failure must not stop the others
                _logger.exception("retail: telling user %s the sales data is unreachable failed", user.id)
