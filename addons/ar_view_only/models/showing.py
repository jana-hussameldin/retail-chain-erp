"""Which methods and buttons only show something.

One answer for the two places that ask: the controller, which refuses every other method
(controllers/dataset.py), and the views, which leave out every other button (models/views.py). A
button a view-only user sees therefore always works, and one that would be refused is not shown.
Whatever runs, a write is still refused on every model (models/base.py).
"""
import re

# Called by the web client to show records; they read and write nothing.
SHOWING = frozenset({
    'onchange', 'default_get', 'read', 'read_group', 'formatted_read_group',
    'formatted_read_grouping_sets', 'read_progress_bar', 'has_access', 'activity_format',
    'web_search_read', 'web_read', 'web_read_group', 'web_name_search', 'name_search',
    'action_open_document', 'action_get', 'lazy_session_info', 'onchange_batch',
    'message_get_followers', 'display_name_for', 'mail_allowed_qweb_expressions', 'has_demo_data',
    # Marks the user's own place in a conversation, on every sign-in.
    'channel_fetched',
})

# The user's own settings, browser notifications and seen tours: every method on them is open.
OWN_MODELS = ('res.users.settings', 'mail.push.device', 'web_tour.tour')

# Named after what they read: get_views, search_count, fetch_overview, check_access...
READS = re.compile(r'^(get|fetch|search|check|fields)_')

# Buttons named after what they open, print or step to.
OPENS = re.compile(
    r'^action_(\w+_)?(view|print|preview)(_|$)|^action_(see|show)_|_attendance_maps$'
    r'|_(current|previous|next)_(month|cycle)$'
    r'|_(details|calendar|shift_history|week_scans|jobs_board_open)$')
OPENS_BY_NAME = frozenset({
    'action_open_task', 'action_open_rows', 'action_open_attachments', 'action_open_website',
    'action_open_branch_company', 'action_retail_open_applicant',
    'action_retail_leave_adjustments', 'open_website_url', 'action_open_calendar_event',
    'action_employee_from_department', 'open_pending_requests', 'print_report',
    'action_documents', 'action_open', 'action_open_accrual_plan_employees',
    'action_open_activities', 'action_open_allocation_department', 'action_open_applications',
    'action_open_close', 'action_open_employee', 'action_open_employees',
    'action_open_last_month_attendances', 'action_open_leave_department', 'action_open_versions',
    'action_talent_pool_stat_button',
})

# What the custom screens read under names of their own.
SCREENS = frozenset({
    'drill', 'review_rows', 'retail_absence_gate', 'retail_home_find',
    'retail_jobs_board', 'retail_jobs_site_url', 'retail_jobs_tabs',
    'retail_month_map', 'retail_month_person', 'retail_month_pick',
    'retail_month_summary',
    'retail_profile_card', 'retail_roster_board', 'retail_shift_entry',
    'retail_shift_history', 'retail_quick_notice', 'review_counts',
})

# An export is not a print (owner: print yes, export no), and the preview before a job is published
# is there to publish it.
CLOSED = re.compile(r'(xlsx|excel|csv|word|docx|template|publish)')


def button_shows(name):
    return bool(name) and not CLOSED.search(name) and (
        name in OPENS_BY_NAME or bool(OPENS.search(name)))


def method_shows(name):
    return name in SHOWING or name in SCREENS or bool(READS.match(name)) or button_shows(name)
