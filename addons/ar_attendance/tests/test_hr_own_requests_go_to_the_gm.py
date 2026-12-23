"""An HR officer's own permission, errand or leave: nobody at a branch decides it.

It waited for the General Manager. HR finishes its own work
, so another HR officer
who decides HR's work decides it -- never the officer -- and the General Manager only when there is
no other.
"""
from unittest.mock import patch

from odoo.tests import new_test_user, tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestHrOwnRequestsGoToTheGm(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.gm_user = new_test_user(self.env, login='rc_hrreq_gm',
                                     groups='base.group_user,ar_hr.group_ceo')
        self.gm = self._employee("GM Decides Requests", user_id=self.gm_user.id)
        self.officer_user = new_test_user(self.env, login='rc_hrreq_hr',
                                          groups='base.group_user,hr.group_hr_user')
        self.officer = self._employee("HR Asking Officer", user_id=self.officer_user.id)

    def test_another_hr_officer_decides_an_hr_officers_own_request(self):
        peer_user = new_test_user(self.env, login='rc_hrreq_peer',
                                  groups='base.group_user,hr.group_hr_user')
        self._employee("HR Peer Officer", user_id=peer_user.id)

        decider = self.officer._retail_request_decider()

        # The first by login: on a copy of production, a real officer may come before the peer.
        self.assertTrue(decider)
        self.assertNotEqual(decider, self.officer, "never the officer's own")
        self.assertTrue(decider.user_id.has_group('hr.group_hr_user'))
        self.assertTrue(decider.user_id._retail_decides_hr_work())

    def test_nobody_who_only_watches_decides_it(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        watcher = new_test_user(self.env, login='rc_hrreq_watch', groups=(
            'base.group_user,hr.group_hr_user,retail_dashboard.group_watch_only'))
        Board = type(self.env['retail.task.board'])
        with patch.object(Board, '_retail_hr_officers',
                          lambda board: self.officer_user | watcher):
            gm = self.env['res.users']._retail_general_managers().sorted('id')[:1]
            self.assertEqual(self.officer._retail_request_decider(),
                             gm._retail_own_employee(),
                             "with no other officer who decides, the General Manager")

    def test_the_general_managers_own_request_is_not_his_own_to_decide(self):
        self.assertNotEqual(self.gm._retail_request_decider(), self.gm)

    def test_a_branch_employee_is_untouched(self):
        worker = self._employee("Plain Branch Worker")
        self.assertNotEqual(worker._retail_request_decider(), self.gm)
