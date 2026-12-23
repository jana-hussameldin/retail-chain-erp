from datetime import timedelta
from unittest.mock import patch

import psycopg2

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestActivity(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Session = cls.env['retail.activity.session']
        cls.Event = cls.env['retail.activity.event']
        cls.user = new_test_user(cls.env, login='rc_act_user')
        # Someone who may edit contacts, the model these tests track.
        cls.doer = new_test_user(cls.env, login='rc_act_doer2',
                                 groups='base.group_user,base.group_partner_manager')
        cls.env['ir.config_parameter'].sudo().set_param(
            'retail_activity.tracked_models', 'res.partner')

    def test_a_session_opens_and_the_same_touch_keeps_it(self):
        session = self.Session._retail_open_or_touch(self.user.id)
        self.assertTrue(session.date_start)
        self.assertTrue(session.is_live)
        self.assertFalse(session.date_end)
        again = self.Session._retail_open_or_touch(self.user.id)
        self.assertEqual(session, again, "a touch within the window keeps one session")
        self.assertEqual(self.Session.search_count([('user_id', '=', self.user.id)]), 1)

    def test_an_idle_gap_starts_a_fresh_session_and_measures_the_stay(self):
        first = self.Session._retail_open_or_touch(self.user.id)
        # Drag it into the past, past the idle window, then close idle ones as the cron does.
        old = fields.Datetime.now() - timedelta(hours=2)
        first.write({'date_start': old, 'last_seen': old})
        self.Session._retail_close_idle()
        self.assertTrue(first.date_end, "an idle session is closed")
        self.assertAlmostEqual(first.duration_hours, 0.0, places=2,
                               msg="start and last touch were the same instant")
        # A touch now opens a second session rather than reviving the old one.
        second = self.Session._retail_open_or_touch(self.user.id)
        self.assertNotEqual(first, second)

    def test_a_touch_within_the_minute_leaves_the_row_alone(self):
        session = self.Session._retail_open_or_touch(self.user.id)
        seen = session.last_seen
        with patch.object(type(session), '_retail_touch') as touch:
            self.Session._retail_open_or_touch(self.user.id)
        touch.assert_not_called()
        self.assertEqual(session.last_seen, seen)

    def test_a_session_row_held_by_another_request_is_skipped_not_waited_on(self):
        """a long button held this row, and every other request of the same person
        waited behind it for up to twenty minutes."""
        session = self.Session._retail_open_or_touch(self.user.id)
        old = fields.Datetime.now() - timedelta(minutes=5)
        session.write({'last_seen': old})
        session.flush_recordset()
        cr = self.env.cr
        execute = cr.execute

        def locked(query, params=None, log_exceptions=True):
            if 'NOWAIT' in str(query):
                raise psycopg2.errors.LockNotAvailable("could not obtain lock")
            return execute(query, params, log_exceptions)

        with patch.object(cr, 'execute', side_effect=locked):
            again = self.Session._retail_open_or_touch(self.user.id)
        self.assertEqual(again, session, "the same session, untouched")
        self.assertEqual(session.last_seen, old)
        self.assertEqual(self.Session.search_count([('user_id', '=', self.user.id)]), 1)

    def test_login_leaves_a_line(self):
        self.user.with_context(retail_activity_force=True)._update_last_login()
        event = self.Event.search([('user_id', '=', self.user.id), ('kind', '=', 'login')])
        self.assertTrue(event, "a login is recorded")
        self.assertFalse(event[0].is_change, "a login is not a change")

    def _partners(self):
        return self.env['res.partner'].with_user(self.doer).with_context(
            retail_activity_force=True)

    def test_a_change_to_a_tracked_model_is_recorded_once_for_the_call(self):
        partners = self._partners().create([{'name': 'Act One'}, {'name': 'Act Two'}])
        event = self.Event.search([('user_id', '=', self.doer.id), ('model_name', '=', 'res.partner'),
                                   ('kind', '=', 'create')], order='create_date desc', limit=1)
        self.assertTrue(event, "the create is recorded")
        self.assertEqual(event.res_count, 2, "two rows in one call is one event of two")
        self.assertIn('Act One', event.res_name, "the records are named")
        self.assertTrue(event.is_change)

    def test_an_edit_says_what_changed_and_to_what(self):
        partner = self._partners().create({'name': 'Before'})
        partner.write({'name': 'After', 'ref': 'R-7'})
        event = self.Event.search([('user_id', '=', self.doer.id), ('kind', '=', 'write')],
                                  order='id desc', limit=1)
        self.assertEqual(event.res_name, 'Before', "told by the name it had")
        self.assertIn('After', event.detail)
        self.assertIn('R-7', event.detail)
        sentence = self.env['retail.activity.dashboard']._sentence(event)
        self.assertIn('«Before»', sentence)

    def test_a_file_attached_and_a_record_opened_are_recorded(self):
        partner = self._partners().create({'name': 'With a file'})
        self.env['ir.attachment'].with_user(self.doer).with_context(
            retail_activity_force=True).create({
                'name': 'contract.pdf', 'res_model': 'res.partner', 'res_id': partner.id,
                'raw': b'%PDF-1.4'})
        upload = self.Event.search([('user_id', '=', self.doer.id), ('kind', '=', 'upload')])
        self.assertEqual((upload.detail, upload.res_name), ('contract.pdf', 'With a file'))
        partner.with_user(self.doer).with_context(retail_activity_force=True) \
            .web_read({'name': {}})
        partner.with_user(self.doer).with_context(retail_activity_force=True) \
            .web_read({'name': {}})
        views = self.Event.search_count([('user_id', '=', self.doer.id), ('kind', '=', 'view')])
        self.assertEqual(views, 1, "the same record opened again soon after is one look")

    def test_the_owner_is_not_followed(self):
        owner = self.env.ref('base.user_admin')
        self.env['res.partner'].with_user(owner).with_context(
            retail_activity_force=True).sudo(False).create({'name': 'By the owner'})
        self.assertFalse(self.Event.search_count([('user_id', '=', owner.id)]))
        rows = self.env['retail.activity.dashboard'].with_user(owner).get_accounts()['rows']
        self.assertNotIn(owner.id, [r['id'] for r in rows])

    def test_an_untracked_model_is_left_alone(self):
        self.env['ir.config_parameter'].sudo().set_param(
            'retail_activity.tracked_models', 'res.partner')
        before = self.Event.search_count([])
        self.env['res.currency'].with_context(retail_activity_force=True).search([], limit=1)
        # A read writes nothing, and a model not in the list writes nothing either.
        self.assertEqual(self.Event.search_count([]), before)

    def test_nobody_else_reads_the_overview(self):
        with self.assertRaises(AccessError):
            self.env['retail.activity.dashboard'].with_user(self.user).get_overview()

    def test_the_overview_reads_for_the_owner(self):
        owner = self.env.ref('base.user_admin')
        self.assertTrue(owner.has_group('retail_activity.group_activity_owner'))
        data = self.env['retail.activity.dashboard'].with_user(owner).get_overview()
        for key in ('hero', 'cards', 'management', 'live', 'since', 'period'):
            self.assertIn(key, data)
        self.assertEqual({c['id'] for c in data['cards']}, {'used', 'hours', 'changes', 'offhours'})
        hero = data['hero']
        self.assertEqual(hero['active'] + hero['rare'] + hero['never'], hero['total'])

    def test_the_period_is_the_boards_own(self):
        owner = self.env.ref('base.user_admin')
        Dashboard = self.env['retail.activity.dashboard'].with_user(owner)
        month = Dashboard.get_overview({'period': 'month'})['period']
        start, end, _a, _b = self.env['retail.dashboard'].sudo()._period_bounds({'period': 'month'})
        self.assertEqual((month['start'], month['end']),
                         (fields.Date.to_string(start), fields.Date.to_string(end)))
        custom = Dashboard.get_accounts({'period': 'custom', 'date_from': '2026-10-01',
                                         'date_to': '2026-10-03'})
        self.assertEqual(custom['period']['days'], 3)
        self.assertTrue(all(len(r['dots']) == 3 for r in custom['rows']))

    def test_the_accounts_screen_puts_the_active_first_with_their_last_visit(self):
        self.Session._retail_open_or_touch(self.user.id)
        owner = self.env.ref('base.user_admin')
        data = self.env['retail.activity.dashboard'].with_user(owner).get_accounts()
        rows = data['rows']
        # A row per account, since a branch works through one shared login.
        owners = self.env.ref('retail_activity.group_activity_owner').user_ids
        self.assertEqual(len(rows), self.env['res.users'].search_count(
            [('share', '=', False), ('id', 'not in', owners.ids)]))
        self.assertEqual(rows[0]['status'], 'online')
        mine = next(r for r in rows if r['id'] == self.user.id)
        self.assertTrue(mine['last_seen'])
        self.assertTrue(mine['today'])
        self.assertTrue(mine['dots'][-1], "today is the last dot of the period")
        statuses = [r['status'] for r in rows]
        order = ['online', 'active', 'rare', 'never']
        self.assertEqual(statuses, sorted(statuses, key=order.index), "the active before the rest")
        with self.assertRaises(AccessError):
            self.env['retail.activity.dashboard'].with_user(self.user).get_accounts()

    def test_an_account_shows_what_it_did(self):
        """"""
        # With a language: Odoo writes the missing one itself, and that is a change too.
        partners = self._partners().create([{'name': 'Did One', 'lang': 'en_US'},
                                            {'name': 'Did Two', 'lang': 'en_US'}])
        partners.write({'ref': 'x'})
        owner = self.env.ref('base.user_admin')
        Dashboard = self.env['retail.activity.dashboard'].with_user(owner)
        data = Dashboard.get_account(self.doer.id)
        did = {row['model']: row for row in data['did']}
        self.assertEqual((did['res.partner']['create'], did['res.partner']['write']), (2, 2))
        self.assertEqual(data['figures']['changes'], 4)
        self.assertTrue(data['days'] and data['days'][0]['items'], "everything it did, in order")
        row = next(r for r in Dashboard.get_accounts()['rows'] if r['id'] == self.doer.id)
        self.assertIn('4', row['did'], "the accounts table names the busiest screen and its count")
