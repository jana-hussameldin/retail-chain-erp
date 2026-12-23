{
    'name': "View Only Access",
    'version': '1.1.1',
    'summary': "A role that sees every app and every record, and changes nothing",
    'category': 'Hidden',
    'license': 'LGPL-3',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    'depends': ['base', 'web', 'mail'],
    'data': [
        'security/view_only_group.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ar_view_only/static/src/view_only.js',
            'ar_view_only/static/src/view_only.scss',
        ],
    },
    'installable': True,
}
