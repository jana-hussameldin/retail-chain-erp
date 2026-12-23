{
    'name': "Retail Chain - Time Off",
    'version': '19.0.1.27.0',
    'category': 'Human Resources',
    'summary': "Un-defers Time Off: eight leave types with no balance yet, routed the way a "
               "permission already is.",
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    'license': 'LGPL-3',
    # The leave module was deferred by explicit decision until the owner gave the routing and the
    # first set of leave types. This module is that decision, and nothing more: it curates
    # hr_holidays' own data and routes its own approver field, and touches no file of hr_holidays
    # itself. Phase 2 -- accrual, caps, sick-pay tiers, paid percentages -- is a deliberate gap, not
    # an oversight, and annual leave in particular has NO BALANCE AT ALL yet: anybody can request
    # any number of days and HR is the only check. See docs/reference/22-ar-leave.md. ar_attendance
    # so an approved leave stops the attendance engine from recording the same day as an absence
    # (models/retail_attendance_day.py).
    'depends': ['ar_hr', 'ar_attendance', 'hr_holidays'],
    'data': [
        'security/retail_leave_dashboard_access.xml',
        'data/hr_leave_type_data.xml',
        'data/retail_public_holiday_data.xml',
        'security/ir.model.access.csv',
        'security/retail_switcher_rules.xml',
        'views/retail_leave_policy_views.xml',
        'views/retail_public_holiday_views.xml',
        'views/retail_rest_compensation_views.xml',
        'views/retail_leave_adjustment_views.xml',
        'security/retail_absence_review_security.xml',
        'views/retail_absence_review_views.xml',
        'views/retail_day_decision_views.xml',
        'views/retail_month_close_fix_views.xml',
        'views/retail_no_sample_views.xml',
        'data/retail_leave_routing.xml',
        'data/retail_absence_reminder_data.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ar_leave/static/src/absence_gate/absence_gate.js',
            'ar_leave/static/src/absence_gate/absence_gate.xml',
            'ar_leave/static/src/absence_gate/absence_gate.scss',
        ],
    },
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': False,
    'auto_install': False,
}
