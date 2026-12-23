"""Who may chat with whom.

Discuss is open to the owner, the CCO, the GM, the operations manager and HR -- the holders of
ar_hr.group_chat. Management (anyone whose role spans every branch) may start a conversation with
anyone; anybody else given the group may start one with management only.

Enforced where a conversation is started or widened -- a direct chat, a group, a member added, a
channel created -- and in the person search that offers who to start one with. Replying inside a
conversation somebody else opened is not a new decision and is left alone, and so is the system
itself (the reminder bot, the roster notices), which opens its chats as the superuser.
"""
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.ar_hr import org_chart

_logger = logging.getLogger(__name__)

# The roles that span every branch: whoever holds one is management for the purpose of chat.
CHAT_EVERYWHERE_GROUPS = (
    'ar_hr.group_ceo', 'ar_hr.group_executive_viewer', 'ar_hr.group_operations_manager',
    'hr.group_hr_user',
)


class ResUsersChat(models.Model):
    _inherit = 'res.users'

    # The four by name (the owner by his login), as HR's sheets spell them.
    CHAT_NAMES = org_chart.CHAT_WITH
    CHAT_DONE = 'ar_hr.chat_opened'

    def _retail_chat_everywhere(self):
        self.ensure_one()
        return any(self.has_group(group) for group in CHAT_EVERYWHERE_GROUPS)

    def _retail_chat_trusted(self):
        """The system and the administrator are not held by the chat rule."""
        return self.env.su or self.env.user._is_superuser() or self.env.user._is_system()

    @api.model
    def _retail_chat_allowed_users(self):
        """The internal users the current user may start a conversation with."""
        user = self.env.user
        Users = self.sudo().with_context(active_test=True)
        if not user.has_group('ar_hr.group_chat'):
            return Users.browse()
        internal = Users.search([('share', '=', False)])
        if user._retail_chat_everywhere():
            return internal
        # Management that is in the chat itself.
        return internal.filtered(
            lambda u: u.has_group('ar_hr.group_chat') and u._retail_chat_everywhere())

    @api.model
    def _retail_check_chat_partners(self, partners):
        """Refuse, in words, a conversation with anybody the current user may not reach."""
        if self._retail_chat_trusted():
            return
        user = self.env.user
        others = partners.sudo() - user.partner_id
        if not others:
            return
        if not user.has_group('ar_hr.group_chat'):
            raise UserError(_(
                "Chat is open to senior management, operations and HR. Ask HR if you "
                "need it."))
        allowed = self._retail_chat_allowed_users().partner_id
        refused = others - allowed
        if refused:
            raise UserError(_(
                "You cannot start a conversation with %(names)s: you can chat with the "
                "management only.",
                names=", ".join(refused.mapped('name'))))

    @api.model
    def _retail_open_chat(self):
        """Give the four their chat, open Discuss to the chat group only, and take #general away.

        Once, behind a marker: HR adding or removing somebody afterwards is a decision an upgrade
        must not undo. #general is archived, not deleted -- every user is in it, so the branches
        would read one another there -- and it comes back by unarchiving it.
        """
        Param = self.env['ir.config_parameter'].sudo()
        if Param.get_param(self.CHAT_DONE):
            return
        group = self.env.ref('ar_hr.group_chat')
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        people = Employee.browse()
        owner = self.sudo().search([('login', 'in', self.OWNER_LOGINS)], order='id', limit=1)
        users = owner
        everyone = Employee.search([('user_id', '!=', False)])
        for name in self.CHAT_NAMES:
            found = everyone.filtered(
                lambda e: self._retail_name_key(e.name) == self._retail_name_key(name))
            if len(found) == 1:
                people |= found
            else:
                _logger.warning("Chat: %s matches %d employees with a login; skipped.",
                                name, len(found))
        users |= people.user_id
        users.sudo().write({'group_ids': [(4, group.id)]})

        menu = self.env.ref('mail.menu_root_discuss', raise_if_not_found=False)
        if menu:
            menu.sudo().write({'active': True, 'group_ids': [(6, 0, group.ids)]})
        general = self.env.ref('mail.channel_all_employees', raise_if_not_found=False)
        if general:
            general.sudo().active = False
        Param.set_param(self.CHAT_DONE, fields.Date.context_today(self).isoformat())


class ResUsersGeneralManager(models.Model):
    _inherit = 'res.users'

    # The General Manager. The CCO leaves it in retail_dashboard; this puts the GM in, once he has a
    # login.
    GENERAL_MANAGER_NAME = org_chart.GENERAL_MANAGER
    GENERAL_MANAGER_DONE = 'ar_hr.general_manager_assigned'

    @api.model
    def _retail_assign_general_manager(self):
        """Once, behind a marker set only when it happened: until the GM has a login there is
        nobody to give the group to, and every upgrade tries again."""
        Param = self.env['ir.config_parameter'].sudo()
        if Param.get_param(self.GENERAL_MANAGER_DONE):
            return
        key = self._retail_name_key
        found = self.env['hr.employee'].sudo().search([('user_id', '!=', False)]).filtered(
            lambda e: key(e.name) == key(self.GENERAL_MANAGER_NAME))
        if len(found) != 1:
            _logger.warning("General Manager: %s matches %d employees with a login; not yet "
                            "assigned.", self.GENERAL_MANAGER_NAME, len(found))
            return
        found.user_id.sudo().write({'group_ids': [(4, self.env.ref('ar_hr.group_ceo').id),
                                                  (4, self.env.ref('ar_hr.group_chat').id)]})
        Param.set_param(self.GENERAL_MANAGER_DONE, fields.Date.context_today(self).isoformat())

    # The operations manager. Until now nothing gave him the group, so overtime, travel and the
    # supervisors' requests went to whoever happened to hold it.
    OPERATIONS_MANAGER_NAME = "وائل منير"
    OPERATIONS_MANAGER_DONE = 'ar_hr.operations_manager_assigned'

    @api.model
    def _retail_assign_operations_manager(self):
        """Once, behind a marker set only when it happened, like the General Manager's."""
        Param = self.env['ir.config_parameter'].sudo()
        if Param.get_param(self.OPERATIONS_MANAGER_DONE):
            return
        key = self._retail_name_key
        found = self.env['hr.employee'].sudo().search([('user_id', '!=', False)]).filtered(
            lambda e: key(e.name) == key(self.OPERATIONS_MANAGER_NAME))
        if len(found) != 1:
            _logger.warning("Operations Manager: %s matches %d employees with a login; not yet "
                            "assigned.", self.OPERATIONS_MANAGER_NAME, len(found))
            return
        found.user_id.sudo().write({'group_ids': [
            (4, self.env.ref('ar_hr.group_operations_manager').id),
            (4, self.env.ref('ar_hr.group_chat').id)]})
        Param.set_param(self.OPERATIONS_MANAGER_DONE,
                        fields.Date.context_today(self).isoformat())

    @api.model
    def _retail_open_chat_to_hr(self):
        """HR is in the chat. hr.group_hr_user implies the chat group from
        now on, but an implied group reaches an existing member only when their own groups are
        next written, so the HR accounts that already exist are given it here, every upgrade."""
        hr = self.env.ref('hr.group_hr_user', raise_if_not_found=False)
        chat = self.env.ref('ar_hr.group_chat', raise_if_not_found=False)
        if hr and chat:
            hr.sudo().user_ids.filtered(lambda u: chat not in u.all_group_ids).write(
                {'group_ids': [(4, chat.id)]})

    def _retail_is_watch_only(self):
        """Whether this user only watches (the owner and the CCO): reads everything, approves and
        is asked nothing.

        The group belongs to retail_dashboard, which depends on this module, so it is looked
        up by xmlid; on a database without that module nobody is watch-only.
        """
        self.ensure_one()
        # By id, from the cached xmlid table: env.ref asked the database on every call, and this is
        # asked per user per recipient list.
        watch_id = self.env['ir.model.data']._xmlid_to_res_id(
            'retail_dashboard.group_watch_only')
        return bool(watch_id) and watch_id in self.sudo().all_group_ids.ids

    def _retail_is_gm_approver(self):
        """Whether this user signs where the General Manager signs, e.g.
        ``self.env.su or self.env.user._retail_is_gm_approver``.

        True for the administrator, who keeps everything; otherwise the CEO group, unless the
        user only watches -- the owner holds the group to read what the GM reads, not to approve
. The system acting (env.su) is the caller's to let through: env.user
        is always a sudo record, so env.su here would say yes to everybody.
        """
        self.ensure_one()
        if self._is_system():
            return True
        return self.has_group('ar_hr.group_ceo') and not self._retail_is_watch_only()

    def _retail_decides_hr_work(self):
        """Whether this user approves HR's own work himself, at once and with nobody after him:
        a wage, a payslip, a penalty, a settlement and its undoing, a day confirmed by hand.

        Every HR officer,
        and whoever signs where the General Manager signs, who may still do anything HR does.
        Not somebody who only watches, whatever group he holds to read. What stays the General
        Manager's alone -- the month's close, an advance above the cap, leave paid out in cash --
        asks _retail_is_gm_approver instead. Nobody decides about their own pay either way:
        that refusal sits with each act, which knows whose pay it is.
        """
        self.ensure_one()
        if self._retail_is_gm_approver():
            return True
        return self.has_group('hr.group_hr_user') and not self._retail_is_watch_only()

    @api.model
    def _retail_general_managers(self):
        """Whoever confirms what HR changes by hand: the CEO group, less the
        administrator and anybody who only watches."""
        return self.env.ref('ar_hr.group_ceo').sudo().all_user_ids.filtered(
            lambda u: u.active and not u.share and not u._is_system()
            and not u._retail_is_watch_only())

    @api.model
    def _retail_operations_managers(self):
        return self.env.ref('ar_hr.group_operations_manager').sudo().all_user_ids.filtered(
            lambda u: u.active and not u.share and not u._is_system())

    @api.model
    def _retail_tell_general_manager(self, title, body, action=None, key=None):
        """Put `body` in each GM's chat at once, with a phone notification. `key` is the My Tasks
        entry it belongs to, marked as told so the reminder run does not repeat it."""
        Board = self.env['retail.task.board'].sudo()
        for user in self._retail_general_managers():
            Board._retail_chat(user, body, push={'title': title, 'body': body,
                                                     'action': action})
            if key:
                Board._retail_task_told(user, key)


class DiscussChannelChat(models.Model):
    _inherit = 'discuss.channel'

    def _get_or_create_chat(self, partners_to, pin=True):
        self.env['res.users']._retail_check_chat_partners(
            self.env['res.partner'].browse(partners_to))
        return super()._get_or_create_chat(partners_to, pin=pin)

    @api.model
    def _create_group(self, partners_to, default_display_mode=False, name=''):
        self.env['res.users']._retail_check_chat_partners(
            self.env['res.partner'].browse(list(partners_to)))
        return super()._create_group(partners_to, default_display_mode=default_display_mode,
                                     name=name)

    def _create_channel(self, name, group_id):
        Users = self.env['res.users']
        if not Users._retail_chat_trusted() and not (
                self.env.user.has_group('ar_hr.group_chat')
                and self.env.user._retail_chat_everywhere()):
            raise UserError(_("Channels are opened by the management. Start a chat or a group "
                              "with the people you need instead."))
        return super()._create_channel(name, group_id)

    def _add_members(self, *, guests=None, partners=None, users=None, **kwargs):
        added = (partners or self.env['res.partner']) | (
            users.partner_id if users else self.env['res.partner'])
        self.env['res.users']._retail_check_chat_partners(added)
        return super()._add_members(guests=guests, partners=partners, users=users, **kwargs)


class ResPartnerChat(models.Model):
    _inherit = 'res.partner'

    @api.readonly
    @api.model
    def _search_for_channel_invite(self, store, search_term, channel_id=None, limit=30):
        return super(ResPartnerChat, self.with_context(retail_chat_invite=True)) \
            ._search_for_channel_invite(store, search_term, channel_id=channel_id, limit=limit)

    @api.model
    def _search(self, domain, *args, **kwargs):
        if self.env.context.get('retail_chat_invite') \
                and not self.env['res.users']._retail_chat_trusted():
            allowed = self.env['res.users']._retail_chat_allowed_users().partner_id
            domain = list(domain) + [('id', 'in', allowed.ids)]
        return super()._search(domain, *args, **kwargs)
