# Engineering notes

Odoo 19 behaviours that fail silently, found while building this system, and the guard each one
now has. Most of them pass every test until real data or a real browser reaches them.

## ORM and schema

- **`_sql_constraints` is gone in Odoo 19.** The old list is ignored without a warning: no index,
  and every duplicate is accepted. Use `models.Constraint(...)` or `models.UniqueIndex(...)`.
  *Guard:* a test that inserts the duplicate and expects the database to refuse it.
- **A constraint that cannot be built on existing data is only a WARNING**, and `-u` still exits 0.
  The constraint row is written, the index does not exist. *Guard:* a `pre-` migration that refuses
  the upgrade and names the duplicates.
- **Payslips confirmed twice at the same moment.** The duplicate check was a `SELECT` before
  `COMMIT`; two users confirming together both passed. *Fix:* a partial unique index on
  `(employee_id, date_from)` where the payslip is done and not a refund. A plain `UNIQUE` would be
  wrong: drafts and refunds repeat legitimately.
- **A non-stored computed figure on a confirmed document can change after confirmation** when the
  confirmation itself moves its sources (a deduction becomes `posted`, an advance's balance hits
  zero). *Fix:* freeze the figures at confirmation, before writing the state.
- **`related` + `store=True` does not freeze a value.** It recomputes when the source changes. A
  historical value (the branch a punch was made in) is a plain field copied in `create()`.
- **Never name a model method after an ORM method.** A `_check_access(self)` on one model replaced
  `BaseModel._check_access(operation)` for that model, and `has_access()` raised `TypeError` in an
  unrelated screen elsewhere in the system.

## Views and the browser

- **View domains are evaluated in the browser by py.js, not Python.** `context_today().replace(day=1)`
  passes every server check and crashes the screen on open. Use
  `context_today() + relativedelta(day=1)`. *Guard:* a test that scans every arch for unsupported
  date methods.
- **A list-header button cannot call an `@api.model` method.** The browser sends the selected ids,
  even `[]`, and Odoo 19 refuses them. The Python test that calls the method directly passes.
  *Guard:* tests call it the way the browser does, `call_kw(Model, 'method', [[]], {})`.
- **"Zero or empty" in a domain loses the empty.** `('wage', 'in', [0, False])` becomes
  `wage IN (0)` because `0 == False`. Use `['|', ('wage', '=', False), ('wage', '<=', 0)]`.
- **Arrows in RTL.** Odoo already flips `fa-angle-*` under `.o_rtl`, so an arrow written
  right-to-left "for Arabic" is flipped twice.

## Security

- **ACL and record rule are two separate gates.** Holding the ACL is not enough when a rule from
  another module narrows the rows.
- **A whole form fails if one field on it is unreadable.** `web_read` asks for every field of the
  form. *Guard:* tests open the form with its own field spec as the role, not `read()` of chosen
  fields.
- **Moving an approval to another role** means moving approve, refuse and reset together, and
  checking that the new approver can read what they approve.
- **Separation of duties is enforced on the person, not the group**, in code, against `env.uid`.

## Data and migrations

- **`noupdate` protects a record only while it exists.** Deleted, it is created again on the next
  upgrade. A one-time seed is marked with an `ir.config_parameter`, which is the only thing that
  tells "never installed" from "deliberately removed".
- **A migration script below the installed manifest version is skipped without a word.** The
  version moves in the same commit as the script.
- **Rates are not amounts.** An hourly rate stored as `Monetary` is rounded to two decimals and the
  line stops reconciling. Rates are `Float(digits=(16, 4))`; only the final amount is `Monetary`.

## Tests and CI

- **A test run that was killed can report "0 failed".** The check is that the result line exists
  with a sensible count, not that no failure was printed.
- **Browser tests are SKIPPED, not failed,** when Chrome or `websocket-client` is missing. CI fails
  the build if the log says the browser was not found.
- **A test file not imported in `tests/__init__.py` never runs.** `tools/checks.py` catches it.
