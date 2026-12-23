{
    'name': "Retail Chain Activity",
    'version': '19.0.1.1.0',
    'summary': "Who opens the system, who is using it, who did what -- for the owner alone",
    'category': 'Human Resources',
    'license': 'LGPL-3',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    # A module of its own so the tracking can be switched off without touching anything it
    # watches. It depends on the dashboard only to reuse the senior-management reading groups
    # it already defines. Nothing depends on this module.
    'depends': [
        'retail_dashboard',
    ],
    'data': [
        'security/retail_activity_security.xml',
        'security/ir.model.access.csv',
        'views/retail_activity_views.xml',
        'views/retail_activity_dashboard.xml',
        'views/retail_activity_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'retail_activity/static/src/utils.js',
            'retail_activity/static/src/screen.js',
            'retail_activity/static/src/accounts/accounts.js',
            'retail_activity/static/src/accounts/accounts.xml',
            'retail_activity/static/src/account/account.js',
            'retail_activity/static/src/account/account.xml',
            'retail_activity/static/src/dashboard/activity_dashboard.js',
            'retail_activity/static/src/dashboard/activity_dashboard.xml',
            'retail_activity/static/src/dashboard/activity_dashboard.scss',
        ],
    },
    'installable': True,
    'application': False,
}
