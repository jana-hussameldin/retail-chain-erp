"""Sign-in protection beyond the address.

nginx limits each address and Odoo cools an address down after five failures, but both count per
address -- and Odoo's count lives in each worker's memory, five workers, wiped on every restart.
Many addresses, or one IPv6 network, walk a password list through both. This counts per account,
in the database: every worker sees it, a restart keeps it. It wraps Odoo's own sign-in rather than
replacing it, so Odoo's cooldown still applies first.

Two locks. Ten failures from one network lock the account for that network
only: a lock on the whole account let anybody who knew a login -- they follow name@example.com
-- keep the General Manager out with ten guesses every quarter of an hour. Fifty failures from
anywhere lock the account everywhere, which is what still stops a password list spread over many
addresses. An IPv6 address counts as its /64, as in nginx's limits: one subscriber holds all of it.

Every failed sign-in is also kept, with its address, for the admin's screen and the daily report,
and logged as "retail: failed login" for fail2ban on the server (deploy/fail2ban/).
"""
import ipaddress
import logging
from datetime import timedelta

from markupsafe import Markup

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessDenied, UserError
from odoo.http import request
from odoo.modules import module as odoo_module

_logger = logging.getLogger(__name__)

PARAM_LOCK_AFTER = 'ar_hr.login_lock_after'
PARAM_LOCK_WINDOW = 'ar_hr.login_lock_window_minutes'
PARAM_LOCK_MINUTES = 'ar_hr.login_lock_minutes'
DEFAULT_LOCK_AFTER = 10
DEFAULT_LOCK_WINDOW = 15
DEFAULT_LOCK_MINUTES = 15
# The account-wide lock, as a multiple of the per-network one.
ACCOUNT_LOCK_FACTOR = 5
KEEP_DAYS = 90


class RetailLoginAttempt(models.Model):
    _name = 'retail.login.attempt'
    _description = "Failed Sign-in"
    _order = 'id desc'

    login = fields.Char(required=True, index=True, readonly=True)
    remote_addr = fields.Char(string="Address", index=True, readonly=True)
    network = fields.Char(index=True, readonly=True,
                          help="The address, or its /64 for IPv6: what the per-network lock counts.")
    kind = fields.Selection(
        [('failed', "Wrong password"),
         ('locked', "Refused: account locked")],
        required=True, readonly=True, index=True)
    user_id = fields.Many2one('res.users', string="Account", readonly=True, ondelete='set null',
                              help="Empty when the name typed belongs to no account.")
    cleared = fields.Boolean(
        readonly=True, index=True,
        help="No longer counts towards a lock: the account signed in since, or an administrator "
             "unlocked it.")

    _login_time_idx = models.Index("(login, create_date)")

    @api.model
    def _key(self, login):
        return (login or '').strip().lower()

    @api.model
    def _network_of(self, address):
        try:
            ip = ipaddress.ip_address((address or '').strip())
        except ValueError:
            return address or 'n/a'
        if ip.version == 6:
            return str(ipaddress.ip_network('%s/64' % ip, strict=False))
        return str(ip)

    @api.model
    def _current_network(self):
        return self._network_of(request.httprequest.remote_addr if request else 'n/a')

    @api.model
    def _settings(self):
        param = self.env['ir.config_parameter'].sudo()
        return (int(param.get_param(PARAM_LOCK_AFTER, DEFAULT_LOCK_AFTER)),
                int(param.get_param(PARAM_LOCK_WINDOW, DEFAULT_LOCK_WINDOW)),
                int(param.get_param(PARAM_LOCK_MINUTES, DEFAULT_LOCK_MINUTES)))

    @api.model
    def _locked_until(self, login, network=None):
        """When the account typed as `login` may try again from `network` (the current
        request's by default), or None if it may now.

        Locked for that network once `lock_after` of its failures fall inside one window, and
        everywhere once `lock_after` x ACCOUNT_LOCK_FACTOR do; the lock runs from the last of them.
        Counted on the name typed, account or not, so the answer never tells an attacker which
        names exist.
        """
        lock_after, window, minutes = self._settings()
        if lock_after <= 0:
            return None
        network = network or self._current_network()
        now = fields.Datetime.now()
        failures = self.sudo().search(
            [('login', '=', self._key(login)), ('kind', '=', 'failed'), ('cleared', '=', False),
             ('create_date', '>=', now - timedelta(minutes=window + minutes))],
            order='create_date desc')
        locks = [self._lock_end(failures.filtered(lambda row: row.network == network),
                                lock_after, window, minutes),
                 self._lock_end(failures, lock_after * ACCOUNT_LOCK_FACTOR, window, minutes)]
        until = max((end for end in locks if end), default=None)
        return until if until and until > now else None

    @api.model
    def _lock_end(self, failures, threshold, window, minutes):
        """The end of the lock `threshold` failures inside one window set, newest first."""
        dates = failures.mapped('create_date')
        for index in range(len(dates) - threshold + 1):
            newest, oldest = dates[index], dates[index + threshold - 1]
            if newest - oldest <= timedelta(minutes=window):
                return newest + timedelta(minutes=minutes)
        return None

    @api.model
    def _record(self, login, kind):
        """Kept in a transaction of its own: the sign-in that failed is rolled back with its
        request, and the record of it must not be."""
        address = request.httprequest.remote_addr if request else 'n/a'
        _logger.warning("retail: %s login for %r from %s",
                        'failed' if kind == 'failed' else 'locked-out', login, address)
        if odoo_module.current_test:
            # A test runs in one transaction it rolls back itself; a second one would write
            # outside it, where the test cannot see the row and the database keeps it.
            self._create_attempt(self.env, login, address, kind)
            return
        with self.env.registry.cursor() as cr:
            self._create_attempt(api.Environment(cr, SUPERUSER_ID, {}), login, address, kind)

    @api.model
    def _create_attempt(self, env, login, address, kind):
        user = env['res.users'].sudo().with_context(active_test=False).search(
            [('login', '=ilike', (login or '').strip())], limit=1)
        env[self._name].sudo().create({
            'login': self._key(login), 'remote_addr': address, 'kind': kind, 'user_id': user.id,
            'network': self._network_of(address)})

    @api.model
    def _clear(self, login):
        self.sudo().search([('login', '=', self._key(login)), ('cleared', '=', False)]).write(
            {'cleared': True})

    def action_unlock(self):
        """An administrator lets a locked account try again now."""
        if not self.env.user.has_group('base.group_system'):
            raise UserError(_("Only an administrator unlocks an account."))
        for login in set(self.mapped('login')):
            self._clear(login)

    @api.model
    def _cron_retail_login_report(self):
        """Every morning, the administrators hear yesterday's failed sign-ins: how many, which
        accounts were tried most and from where. Nothing is sent after a quiet day."""
        now = fields.Datetime.now()
        rows = self.sudo().search([('create_date', '>=', now - timedelta(days=1))])
        if not rows:
            return 0
        root = self.env.ref('base.user_root')
        admins = self.env.ref('base.group_system').sudo().user_ids.filtered(
            lambda user: user.active and not user.share and user != root)
        Board = self.env['retail.task.board']
        sent = 0
        for user in admins:
            env = Board.with_user(user).with_context(lang=user.lang or 'ar_001').env
            failed = rows.filtered(lambda row: row.kind == 'failed')
            locked = rows - failed
            tops = []
            for field in ('login', 'remote_addr'):
                counts = {}
                for row in rows:
                    counts[row[field]] = counts.get(row[field], 0) + 1
                tops.append(sorted(counts.items(), key=lambda item: -item[1])[:3])
            lines = [env._("%(failed)s wrong passwords, %(locked)s refused while locked.",
                           failed=len(failed), locked=len(locked))]
            lines += [env._("Account tried: %(login)s (%(count)s)", login=login, count=count)
                      for login, count in tops[0]]
            lines += [env._("From address: %(address)s (%(count)s)", address=address, count=count)
                      for address, count in tops[1]]
            body = Markup('').join(Markup('<p>%s</p>') % line for line in lines)
            Board._retail_chat(user, body, push={
                'title': env._("Retail Chain · %(count)s failed sign-ins yesterday",
                               count=len(rows)),
                'body': "\n".join(lines),
            })
            sent += 1
        return sent

    @api.autovacuum
    def _gc_old_attempts(self):
        self.sudo().search(
            [('create_date', '<', fields.Datetime.now() - timedelta(days=KEEP_DAYS))]).unlink()


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _login(self, credential, user_agent_env):
        login = credential.get('login') or ''
        Attempt = self.env['retail.login.attempt']
        until = Attempt._locked_until(login)
        if until:
            Attempt._record(login, 'locked')
            minutes = max(1, int((until - fields.Datetime.now()).total_seconds() // 60) + 1)
            raise AccessDenied(_(
                "Too many wrong passwords for this account. Try again in %(minutes)s minutes, or "
                "ask the administrator to unlock it.", minutes=minutes))
        try:
            auth_info = super()._login(credential, user_agent_env)
        except AccessDenied as error:
            # Odoo's own per-address cooldown refuses without checking the password: not a wrong
            # password, so it does not count towards the account's lock.
            if error.args == AccessDenied().args:
                Attempt._record(login, 'failed')
            raise
        Attempt._clear(login)
        return auth_info
