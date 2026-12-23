{
    'name': "Data Analytics",
    'version': '19.0.1.10.0',
    'summary': "Charts and branch reports for punches, attendance, deductions, overtime and shifts",
    'category': 'Human Resources',
    'license': 'LGPL-3',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    'depends': [
        'ar_hr',
        'ar_attendance',
        'ar_payroll',
        'hr_holidays',
        'retail_dashboard',
    ],
    'data': [
        'security/ir.model.access.csv',
        'views/retail_attendance_analytics_menus.xml',
    ],
    'assets': {
        # Chart.js is not listed here: it is loaded on demand when a dashboard opens, the way
        # Odoo's own graph view does it, instead of shipping it to every backend page.
        'web.assets_backend': [
            'retail_attendance_analytics/static/src/scss/analytics.scss',
            'retail_attendance_analytics/static/src/**/*.js',
            'retail_attendance_analytics/static/src/**/*.xml',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
