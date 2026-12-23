{
    'name': "HR Handbook",
    'version': '19.0.1.4.0',
    'summary': "The HR team's handbook as a page of the system itself, behind an i in the top bar",
    'category': 'Human Resources',
    'license': 'LGPL-3',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    # ar_hr for the three management groups the page is opened by; hr for hr.group_hr_user;
    # retail_dashboard because the handbook's card is added to its welcome page, which is
    # where the mark in the top bar now lands everybody.
    'depends': ['web', 'hr', 'ar_hr', 'retail_dashboard'],
    'data': [
        'views/guide_templates.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'retail_guide/static/src/systray/guide_systray.js',
            'retail_guide/static/src/systray/guide_systray.xml',
            'retail_guide/static/src/systray/guide_systray.scss',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
