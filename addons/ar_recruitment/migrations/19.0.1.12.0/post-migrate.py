"""Published jobs belong to the whole chain: the website runs as the main company, so a published
job left on a branch company was hidden from candidates."""


def migrate(cr, version):
    cr.execute("UPDATE hr_job SET company_id = NULL WHERE is_published AND company_id IS NOT NULL")
