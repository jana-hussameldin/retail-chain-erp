{
    'name': "Retail Chain Dashboard",
    'version': '19.0.1.30.0',
    'summary': "One screen for attendance, payroll and branch figures",
    'category': 'Human Resources',
    'license': 'LGPL-3',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    'depends': [
        'ar_hr',
        'ar_attendance',
        'ar_payroll',
        # The recruitment tab reads applications and branch evaluations.
        'ar_recruitment',
        'ar_travel',
        'hr_holidays',
    ],
    'data': [
        'security/retail_dashboard_security.xml',
        'security/ir.model.access.csv',
        'views/retail_dashboard_views.xml',
        'views/retail_roster_late_views.xml',
        'views/retail_welcome_templates.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'retail_dashboard/static/src/scss/dashboard.scss',
            'retail_dashboard/static/src/unlinked_fingerprints/unlinked_fingerprints.scss',
            'retail_dashboard/static/src/**/*.js',
            'retail_dashboard/static/src/**/*.xml',
        ],
    },
    'installable': True,
    'application': False,
}
