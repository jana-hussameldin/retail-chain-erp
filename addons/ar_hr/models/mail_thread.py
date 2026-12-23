from lxml import html as lxml_html

from odoo import models, tools

# Web push caps the whole payload at 4 KB; the body is cut well before that so the title, icon and
# tap target always fit.
PUSH_BODY_LIMIT = 1500
_BLOCKS = {'p', 'div', 'li', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote'}


def push_text(body):
    """A message's HTML as the lines a phone notification can show.

    Odoo's html2plaintext is written for e-mail: it runs a list onto one line, prints bold as
    *3*, and appends a link's words to the text. Here every paragraph and list item is a line of
    its own, a list item starts with a bullet, and nothing is decorated.
    """
    if tools.is_html_empty(body):
        return ''
    root = lxml_html.fragment_fromstring(str(body), create_parent='div')
    lines, current = [], []

    def flush():
        line = ' '.join(''.join(current).split())
        if line:
            lines.append(line)
        current.clear()

    def walk(node):
        tag = node.tag if isinstance(node.tag, str) else ''
        if tag in _BLOCKS or tag == 'br':
            flush()
            if tag == 'li':
                current.append('• ')
        if node.text and tag not in ('script', 'style'):
            current.append(node.text)
        for child in node:
            walk(child)
            if child.tail:
                current.append(child.tail)
        if tag in _BLOCKS:
            flush()

    walk(root)
    flush()
    text = '\n'.join(lines)
    return text if len(text) <= PUSH_BODY_LIMIT else text[:PUSH_BODY_LIMIT - 1] + '…'


class MailThread(models.AbstractModel):
    """Every phone notification the system sends, laid out for a phone.

    Applies to all of them -- reminders, alerts, the roster, violations, Odoo's own activities --
    since every one is built here. A message posted with `retail_push` in the context also
    carries its own title, tap target and icon number: see retail.task.board._retail_chat.
    """
    _inherit = 'mail.thread'

    def _notify_by_web_push_prepare_payload(self, message, msg_vals=False, force_record_name=False):
        payload = super()._notify_by_web_push_prepare_payload(
            message, msg_vals=msg_vals, force_record_name=force_record_name)
        body = (msg_vals or {}).get('body', message.body)
        if not tools.is_html_empty(body):
            text = push_text(body)
            tracking = self._generate_tracking_message(message)
            payload['options']['body'] = (text + ('\n' + tracking if tracking else '')).strip()
        push = self.env.context.get('retail_push')
        if not push:
            return payload
        payload['title'] = push['title']
        if push.get('body'):
            body = push['body']
            payload['options']['body'] = body if len(body) <= PUSH_BODY_LIMIT \
                else body[:PUSH_BODY_LIMIT - 1] + '…'
        if isinstance(push.get('badge'), int):
            # The number the installed app shows on its icon: static/src/service_worker_badge.js
            payload['options']['data']['retail_badge'] = push['badge']
        if push.get('action'):
            # The service worker opens /odoo/<model>/<res_id>, and the web client reads an
            # "action-<module.xmlid>" segment as that action -- the dot keeps it from being taken
            # for a model name.
            payload['options']['data'].update({'model': 'action-%s' % push['action'],
                                               'res_id': ''})
        return payload
