"""What a view-only user is shown: every screen without the buttons that change something.

Odoo itself leaves out New, the edit mode and Delete once has_access refuses them (models/base.py).
What it does not know about is done here, on each view as it is handed to this user (the cached
view is untouched): a field that may be switched without opening the edit mode (a star, a toggle, a
stage), and the buttons that run something.
"""
from lxml import etree

from odoo import api, models

from .showing import OPENS, button_shows

# Kanban menu entries of Odoo itself; "open" stays.
VIEWS = ('form', 'list', 'kanban', 'calendar', 'hierarchy', 'activity')
KANBAN_CHANGES = ('edit', 'delete', 'archive', 'unarchive', 'set_cover')


class Base(models.AbstractModel):
    _inherit = 'base'

    @api.model
    def get_view(self, view_id=None, view_type='form', **options):
        result = super().get_view(view_id, view_type, **options)
        if view_type != 'search' and self._ar_view_only_uid():
            arch = etree.fromstring(result['arch'])
            self._ar_view_only_arch(arch)
            result['arch'] = etree.tostring(arch, encoding='unicode')
        return result

    @api.model
    def get_views(self, views, options=None):
        result = super().get_views(views, options)
        if self._ar_view_only_uid():
            for view in result['views'].values():
                toolbar = view.get('toolbar') or {}
                if 'action' in toolbar:
                    toolbar['action'] = [
                        action for action in toolbar['action']
                        if self.env['ir.actions.actions']._ar_view_only_shows(action['id'])]
        return result

    def _ar_view_only_arch(self, arch):
        Action = self.env['ir.actions.actions']
        for node in arch.xpath('//button | //a[@type]'):
            kind, name = node.get('type'), node.get('name')
            if node.get('special') == 'cancel' or kind == 'open':
                continue
            if kind == 'action':
                keep = (name or '').isdigit() and Action._ar_view_only_shows(int(name))
            elif kind in (None, 'object'):
                # A link or a tab of the page itself, with nothing to run, is not a change.
                keep = button_shows(name) if name else kind is None
            else:
                keep = kind not in KANBAN_CHANGES
            if not keep:
                self._ar_view_only_drop(node)
        if self._transient:
            # A report is printed, not exported: the choice of Excel or Word is left out.
            for node in arch.xpath("//field[@name='output_format']"):
                node.set('invisible', '1')
            return
        for node in arch.iter('field'):
            node.set('readonly', '1')
        if arch.tag == 'kanban':
            arch.set('records_draggable', '0')
            arch.set('groups_draggable', '0')

    @staticmethod
    def _ar_view_only_drop(node):
        # A field shown on the button may be read elsewhere in the view (a condition, a card).
        view = next((above for above in node.iterancestors() if above.tag in VIEWS), None)
        names = {field.get('name') for field in node.iter('field')} if view is not None else ()
        parent, previous = node.getparent(), node.getprevious()
        if node.tail and previous is not None:
            previous.tail = (previous.tail or '') + node.tail
        elif node.tail:
            parent.text = (parent.text or '') + node.tail
        parent.remove(node)
        for name in sorted(names):
            if not view.xpath('.//field[@name=$name]', name=name):
                hidden = 'column_invisible' if view.tag == 'list' else 'invisible'
                view.insert(0, etree.Element('field', {'name': name, hidden: '1'}))


class IrActionsActions(models.Model):
    _inherit = 'ir.actions.actions'

    @api.model
    def _ar_view_only_shows(self, action_id):
        """Whether the action opens something to look at or to print. A wizard that prints has a
        button for it; any other wizard is there to change something, and so is a form opened on
        no record, or a server action."""
        base = self.sudo().browse(action_id).exists()
        if not base or base.type == 'ir.actions.server':
            return False
        if base.type != 'ir.actions.act_window':
            return True
        action = self.env['ir.actions.act_window'].sudo().browse(action_id)
        Model = self.env.get(action.res_model)
        if Model is None:
            return False
        if not Model._transient:
            return action.view_mode != 'form' or bool(action.res_id)
        form = next((view_id for view_id, kind in action.views if kind == 'form'), False)
        arch = etree.fromstring(Model._get_view_cache(form, 'form')['arch'])
        return any(OPENS.search(button.get('name') or '') for button in arch.iter('button'))


class IrActionsServer(models.Model):
    _inherit = 'ir.actions.server'

    def _can_execute_action_on_records(self, records):
        """A menu may open its screen through a server action, which Odoo lets run only with the
        right to write, or with one of its groups as a real member. For this user the lent groups
        count, and only for what a menu opens; anything it writes is still refused."""
        if not self._ar_view_only_uid():
            return super()._can_execute_action_on_records(records)
        action = self.sudo()
        lent = set(self.env.user._get_group_ids())
        on_menu = self.env['ir.ui.menu'].sudo().search_count(
            [('action', '=', 'ir.actions.server,%s' % self.id)], limit=1)
        if not on_menu or (action.group_ids and not lent & set(action.group_ids.ids)):
            raise self._ar_view_only_error()


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def _visible_menu_ids(self, debug=False):
        """Without the menus that open a wizard made to change something."""
        visible = super()._visible_menu_ids(debug)
        if not self._ar_view_only_uid():
            return visible
        windows = self.sudo().browse(visible).filtered(
            lambda menu: menu.action and menu.action._name == 'ir.actions.act_window')
        Action = self.env['ir.actions.actions']
        hidden = {menu.id for menu in windows if not Action._ar_view_only_shows(menu.action.id)}
        return type(visible)(menu_id for menu_id in visible if menu_id not in hidden)
