from odoo import models

from ..controllers.guide import READER_GROUPS


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _retail_handbook_reader(self):
        """Who opens the handbook: the roles of READER_GROUPS, and the administrator, whom the «i»
        sends there whatever other groups they hold."""
        self.ensure_one()
        return not self.share and (self._is_system()
                                   or any(self.has_group(group) for group in READER_GROUPS))

    def _retail_i_opens_handbook(self):
        """The «i» opens the handbook for the administrator and HR; everybody else lands on his own page,
        with his name, job title and permissions. Management still reaches the handbook from the
        card on that page, the route's own list unchanged."""
        self.ensure_one()
        return not self.share and (self._is_system() or self.has_group('hr.group_hr_user'))


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def session_info(self):
        """Whether the «i» opens the handbook or the person's own page, sent with the page: the
        icon asked four groups over four calls before the top bar could finish drawing."""
        info = super().session_info()
        user = self.env.user
        info['retail_i_opens_handbook'] = bool(user) and user._retail_i_opens_handbook()
        return info
