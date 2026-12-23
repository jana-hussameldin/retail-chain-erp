from datetime import date, datetime, timedelta

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

# A Thursday well in the past, so no cron of the day touches it.
DAY = date(2026, 9, 10)


class RetailInsightsCase(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.Anomaly = self.env['retail.insight.anomaly']
        self.Brief = self.env['retail.daily.brief']
        self.Day = self.env['retail.attendance.day']
        # Written in the general manager's language, which is Arabic on a copy of production.
        self.patch(type(self.Brief), '_retail_lang', lambda brief: 'en_US')

    def _branch(self, name):
        """A branch the way the board counts one: under «الفروع», with a work location."""
        location = self.env['hr.work.location'].create({
            'name': name, 'address_id': self.env.company.partner_id.id})
        return self._department(name, parent_id=self.env.ref('ar_hr.branches_department').id,
                                work_location_id=location.id)

    def _at(self, day, hour, minute=0):
        """A UTC moment on `day`; Cairo is two or three hours ahead, so 06:00 is mid-morning."""
        return datetime.combine(day, datetime.min.time()) + timedelta(hours=hour, minutes=minute)

    def _day(self, employee, day, **values):
        return self.Day.create({'employee_id': employee.id, 'date': day, **values})

    def _detect(self, kind, day=DAY):
        return [values for values in self.Anomaly._retail_detect(day)
                if values['kind'] == kind]
