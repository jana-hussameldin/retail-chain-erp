{
    'name': "Smart Sales",
    'version': '19.0.1.9.0',
    'summary': "True5 sales, stock, receipts, control and our own brands, every figure down to the invoice",
    'category': 'Sales',
    'license': 'LGPL-3',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    # ar_branch_management for the branch companies a True5 store is linked to; nothing here reads
    # HR data. The figures themselves come from retail_sales, not from this database. mail for the
    # review board's history of who moved a card.
    # hr_attendance: the cashiers at work, for the invoices a cashier takes in an hour.
    'depends': ['ar_hr', 'ar_branch_management', 'mail', 'hr_attendance'],
    'data': [
        'security/retail_smart_sales_security.xml',
        'security/ir.model.access.csv',
        'data/retail_sales_brand_data.xml',
        'views/retail_smart_sales_views.xml',
        'views/retail_sales_review_views.xml',
        'views/retail_sales_family_views.xml',
        'views/retail_sales_market_link_views.xml',
        'views/retail_sales_merge_views.xml',
        'views/retail_sales_settings_views.xml',
        'data/retail_sales_review_cron.xml',
        'data/retail_sales_warm_cron.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'retail_smart_sales/static/src/scss/smart_sales.scss',
            'retail_smart_sales/static/src/scss/smart_sales_tables.scss',
            'retail_smart_sales/static/src/**/*.js',
            'retail_smart_sales/static/src/**/*.xml',
        ],
    },
    'installable': True,
    'application': True,
    'auto_install': False,
}
