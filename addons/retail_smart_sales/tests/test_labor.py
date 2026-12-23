"""Invoices a cashier takes in an hour: the mirror's invoices over the cashiers
the fingerprint saw at work, branch by branch and hour by hour."""
from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from odoo import fields

from ..models.features.labor import CASHIER_JOBS, LABOR_BANDS, OPEN_MAX_HOURS
from .common import D_OCT, SalesMirrorCase

CAIRO, UTC = ZoneInfo('Africa/Cairo'), ZoneInfo('UTC')


def _utc(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=CAIRO).astimezone(UTC).replace(tzinfo=None)


class TestLaborHours(SalesMirrorCase):

    def _cashier(self, department, name="Labor Cashier"):
        job = self.env['hr.job'].search([('name', '=', CASHIER_JOBS[0])], limit=1) \
            or self.env['hr.job'].create({'name': CASHIER_JOBS[0]})
        return self.env['hr.employee'].create({
            'name': name, 'department_id': department.id, 'job_id': job.id,
            'private_phone': '01012345678'})

    def test_the_branchs_invoices_of_an_hour_over_its_cashiers_at_work(self):
        zayed = self.env['retail.sales.store'].search([('sto_id', '=', 2)]).department_id
        section = self.env['hr.department'].create({'name': "الكاشير", 'parent_id': zayed.id})
        cashier = self._cashier(section)
        # Every minute of 11 and 12 o'clock, half of 13 o'clock, on the 3rd.
        self.env['hr.attendance'].create({
            'employee_id': cashier.id, 'check_in': _utc(D_OCT, 11), 'check_out': _utc(D_OCT, 13, 30)})

        page = self.page('hours')
        invoices = self.section(page, 'hours')
        column = [c['key'] for c in invoices['cols']].index(2)
        by_hour = {row['hour']: row['cells'][column] for row in invoices['rows']}
        labor = self.section(page, 'labor')
        self.assertEqual([row['label'] for row in labor['rows']], [invoices['cols'][column]['label']],
                         "the Giza has no cashier at work by the fingerprint, so no row")
        hours = [c['key'] for c in labor['cols']]
        self.assertEqual(hours, list(by_hour), "the same hours as the invoices above")
        cells = dict(zip(hours, labor['rows'][0]['cells']))
        self.assertEqual(cells[12], round(by_hour[12] / 1.0, 1), "a whole hour at work")
        if 13 in cells:
            self.assertIsNone(cells[13], "half an hour over the period says nothing yet")
        self.assertEqual(labor['bands'], list(LABOR_BANDS))
        rated = [h for h in hours if h in (11, 12)]
        self.assertEqual(self.kpi(page, 'per_cashier')['value'],
                         round(sum(by_hour[h] for h in rated) / len(rated), 1),
                         "the hours with a cashier at work, as in the matrix")
        # Each cell opens the invoices it counted.
        drill = labor['rows'][0]['cell_drills'][hours.index(12)]
        self.assertEqual(self.drill(drill)['total'], by_hour[12])

    def test_without_a_cashier_at_work_the_section_is_not_drawn(self):
        page = self.page('hours')
        self.assertNotIn('labor', [s['key'] for s in page['sections']])
        self.assertIsNone(self.kpi(page, 'per_cashier')['value'])

    def test_a_queue_and_a_spare_cashier_are_said_as_stretches_of_hours(self):
        Sales = self.env['retail.smart.sales']
        staffed = {2: {9: 6.0, 19: 2.0, 20: 2.0}}
        cells = {9: {2: 10}, 19: {2: 60}, 20: {2: 56}}
        period = {'start': date(2026, 10, 1), 'end': date(2026, 10, 3), 'days': 3}
        with patch.object(type(Sales), '_cashier_hours', lambda self, start, end, stores: staffed):
            kpi, (matrix, moves) = Sales._labor(period, None, {2: 'زايد'}, cells, [9, 19, 20])
        self.assertEqual(matrix['rows'][0]['cells'], [round(10 / 6, 1), 30.0, 28.0])
        self.assertEqual(kpi['value'], round(126 / 10, 1))
        tones = [(n['tone'], n['text']) for n in moves['items']]
        self.assertEqual(len(tones), 2)
        self.assertEqual(tones[0][0], 'bad', "the queue first")
        self.assertIn('7 م', tones[0][1])
        self.assertIn('9 م', tones[0][1], "one stretch, 7 to 9 in the evening")
        self.assertEqual(tones[1][0], 'warn')
        self.assertIn('9 ص', tones[1][1], "two cashiers and more for a handful of invoices at 9")

    def _zayed_cashiers(self, count):
        zayed = self.env['retail.sales.store'].search([('sto_id', '=', 2)]).department_id
        return [self._cashier(zayed, f"Labor Cashier {n}") for n in range(count)]

    def test_the_hours_after_midnight_are_the_business_day_before(self):
        (cashier,) = self._zayed_cashiers(1)
        day = date(2026, 10, 2)
        Attendance = self.env['hr.attendance']
        # Midnight to two on the 2nd is the night of the 1st; on the 3rd, the night of the 2nd.
        Attendance.create({'employee_id': cashier.id, 'check_in': _utc(day, 0), 'check_out': _utc(day, 2)})
        Attendance.create({'employee_id': cashier.id, 'check_in': _utc(day, 20),
                           'check_out': _utc(day + timedelta(days=1), 2)})
        hours = self.env['retail.smart.sales']._cashier_hours(day, day, None)
        self.assertEqual(hours, {2: {20: 1.0, 21: 1.0, 22: 1.0, 23: 1.0, 0: 1.0, 1: 1.0}})

    def test_a_cashier_at_work_now_counts_to_now_and_a_forgotten_check_out_does_not_run_on(self):
        at_work, forgot = self._zayed_cashiers(2)
        now = fields.Datetime.now()
        self.env['hr.attendance'].create({'employee_id': at_work.id, 'check_in': now - timedelta(hours=3)})
        self.env['hr.attendance'].create({'employee_id': forgot.id, 'check_in': now - timedelta(hours=100)})
        today = now.replace(tzinfo=UTC).astimezone(CAIRO).date()
        hours = self.env['retail.smart.sales']._cashier_hours(today - timedelta(days=6), today, None)
        self.assertAlmostEqual(sum(hours[2].values()), 3 + OPEN_MAX_HOURS, places=2)
