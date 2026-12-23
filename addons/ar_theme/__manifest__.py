{
    'name': "Dark and Light Mode",
    'version': '19.0.1.14.0',
    'summary': "One switch, in the top bar and the user menu, that darkens every screen, remembered per person",
    'category': 'Human Resources',
    'license': 'LGPL-3',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    # bus: the notice that an update is about to start reaches the open pages over it.
    # web_responsive (OCA/web): the full-screen apps grid with its search.
    'depends': ['web', 'bus', 'web_responsive'],
    'data': [
        'views/webclient_templates.xml',
        'views/login_templates.xml',
    ],
    'assets': {
        # Odoo compiles this bundle instead of web.assets_web when the colour scheme is dark, and it
        # already carries every module's *.dark.scss. What Community does not ship is the dark
        # palette itself -- the 64 dark files it has are component tweaks -- so the colours come
        # from here. 'before' and not a plain entry: Odoo's own variables are declared with
        # !default, which takes the FIRST value it is given. A file appended after them could not
        # change one.
        'web.assets_web_dark': [
            ('before', 'web/static/src/scss/primary_variables.scss',
             'ar_theme/static/src/scss/dark_variables.scss'),
            'ar_theme/static/src/scss/dark.scss',
        ],
        # The sign-in page (views/login_templates.xml); scoped to body.rc-login.
        'web.assets_frontend': [
            'ar_theme/static/src/scss/login.scss',
        ],
        'web.assets_backend': [
            # The grid's own preferences, an icon in everybody's top bar: English, and nothing in
            # it anybody here needs.
            ('remove', 'web_responsive/static/src/components/apps_menu/apps_menu_preferences.esm.js'),
            'ar_theme/static/src/cairo_today.js',
            'ar_theme/static/src/stale_assets.js',
            'ar_theme/static/src/maintenance_notice.js',
            'ar_theme/static/src/update_soon/update_soon.js',
            'ar_theme/static/src/update_soon/update_soon.xml',
            'ar_theme/static/src/update_soon/update_soon.scss',
            'ar_theme/static/src/brand.js',
            'ar_theme/static/src/brand.xml',
            'ar_theme/static/src/color_scheme_menu.js',
            'ar_theme/static/src/color_scheme_switch.js',
            'ar_theme/static/src/color_scheme_switch.xml',
            'ar_theme/static/src/hide_odoo_links.js',
            'ar_theme/static/src/month_card/month_card.js',
            'ar_theme/static/src/month_card/month_card.xml',
            'ar_theme/static/src/scss/systray.scss',
            'ar_theme/static/src/month_card/month_card.scss',
            'ar_theme/static/src/quick_list/quick_list.js',
            'ar_theme/static/src/quick_list/quick_kanban.js',
            'ar_theme/static/src/quick_list/quick_list.xml',
            'ar_theme/static/src/quick_list/quick_list.scss',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
