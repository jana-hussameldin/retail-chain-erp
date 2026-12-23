{
    'name': "Retail Chain Insights",
    'version': '19.0.1.3.0',
    'summary': "The General Manager's morning brief, the monthly report, and the unusual patterns behind them",
    'category': 'Human Resources',
    'license': 'LGPL-3',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    # A module of its own so the brief can be switched off, or the model behind it replaced,
    # without touching the board or the attendance it reads. Nothing depends on it.
    'depends': [
        'retail_dashboard',
    ],
    'data': [
        'security/ir.model.access.csv',
        'views/retail_daily_brief_page.xml',
        'views/retail_daily_brief_views.xml',
        'views/retail_monthly_report_page.xml',
        'views/retail_monthly_report_views.xml',
        'views/retail_forecast_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'retail_insights/static/src/brief/brief_kanban.scss',
        ],
    },
    'installable': True,
    'application': False,
}
