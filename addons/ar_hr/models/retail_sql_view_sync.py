"""Finds SQL-view models whose view no longer has a column for every stored field, and rebuilds them.

WHY THIS EXISTS
hr.employee.public is not a table: it is a view that hr/models/hr_employee_public.py::init
builds from the fields declared on the model at that moment. On production that view was found
with 24 columns while the model declared 33 -- the nine from hr_holidays and hr_homeworking were
missing -- so every read by a user outside HR failed with
`column hr_employee_public.leave_manager_id does not exist`, the org chart first among them. HR
users never saw it, because they read hr.employee. Nothing logs a view falling behind its model;
the first sign is somebody else's error.

Which operation built the short view was not established: `-u ar_hr` alone was tried on a copy
and rebuilt it correctly. So rather than guard one suspected cause, the deploy asks the database
directly after every upgrade and repairs whatever it finds (deploy/server/sync_sql_views.py).

CASCADE
Odoo drops a view with CASCADE before recreating it, which silently takes every view built on top
of it along. The views depending on the one being rebuilt are therefore noted first and rebuilt
after it, through their own model's init.
"""
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)


class RetailSqlViewSync(models.AbstractModel):
    _name = 'retail.sql.view.sync'
    _description = "SQL view consistency check"

    @api.model
    def _view_models(self):
        """{view name: model name} for every model backed by a real view or materialized view."""
        cr = self.env.cr
        cr.execute("SELECT relname FROM pg_class WHERE relkind IN ('v', 'm')")
        views = {name for name, in cr.fetchall()}
        return {
            model._table: name
            for name, model in self.env.registry.items()
            if not model._auto and not model._abstract and model._table in views
        }

    @api.model
    def _stale_views(self):
        """{model name: [stored fields with no column in its view]}, empty when all is well."""
        cr = self.env.cr
        stale = {}
        for table, name in self._view_models().items():
            cr.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                       [table])
            columns = {column for column, in cr.fetchall()}
            missing = sorted(
                field.name for field in self.env[name]._fields.values()
                if field.store and field.column_type and field.name not in columns)
            if missing:
                stale[name] = missing
        return stale

    @api.model
    def _dependent_views(self, table):
        self.env.cr.execute("""
            SELECT DISTINCT dependent.relname
              FROM pg_depend d
              JOIN pg_rewrite r ON r.oid = d.objid
              JOIN pg_class dependent ON dependent.oid = r.ev_class
              JOIN pg_class source ON source.oid = d.refobjid
             WHERE source.relname = %s AND dependent.relname <> %s
        """, [table, table])
        return [name for name, in self.env.cr.fetchall()]

    @api.model
    def _repair_stale_views(self):
        """Rebuild every stale view, and the views that depend on it. Returns what was stale."""
        stale = self._stale_views()
        if not stale:
            return {}
        view_models = self._view_models()
        for name, missing in stale.items():
            table = self.env[name]._table
            dependents = self._dependent_views(table)
            _logger.warning("retail: view %s was missing %s; rebuilding it%s", table,
                            ', '.join(missing),
                            " and %s" % ', '.join(dependents) if dependents else '')
            self.env[name].init()
            for dependent in dependents:
                if dependent in view_models:
                    self.env[view_models[dependent]].init()
                else:
                    _logger.error("retail: %s depended on %s and belongs to no model, so it "
                                  "could not be rebuilt", dependent, table)
        self.env.registry.clear_cache()
        return stale
