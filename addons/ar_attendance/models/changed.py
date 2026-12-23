"""Writing only what a recalculation actually changed.

The hourly runs recalculate every undecided overtime record and every judged day of the live
window, and almost all of them come out exactly as they were. Writing them anyway set nothing but
write_date: 4,836 hr.attendance updates a run, holding row locks for 20 to 35 seconds on the very
rows managers were approving.
"""


def changed_values(record, values):
    """The part of `values` that differs from what `record` holds, compared the way the field
    would store it -- a Monetary rounded to its currency, a many2one id against a record."""
    record.ensure_one()
    changed = {}
    for name, value in values.items():
        field = record._fields[name]
        new = field.convert_to_record(field.convert_to_cache(value, record), record)
        if new != record[name]:
            changed[name] = value
    return changed


def write_changed(records, values):
    """Write `values` on each of `records` where they differ; returns the records written."""
    written = records.browse()
    for record in records:
        changed = changed_values(record, values)
        if changed:
            record.write(changed)
            written |= record
    return written
