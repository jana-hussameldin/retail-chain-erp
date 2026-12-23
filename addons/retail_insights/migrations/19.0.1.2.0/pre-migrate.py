"""The "scanned at another branch" line is gone: somebody enrolled on every branch's terminal scanning at another one is
normal. The lines already written go with it, before the kind leaves the selection."""


def migrate(cr, version):
    if version:
        cr.execute("DELETE FROM retail_insight_anomaly WHERE kind = 'other_branch'")
