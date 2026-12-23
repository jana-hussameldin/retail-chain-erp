# Architecture

## 1. Modules and layers

Every module depends only on the layers below it. A lower module never imports a higher one: when
it needs an answer only a higher module has, it defines an empty hook and the higher module
extends it with `super()`.

| Layer | Module | Depends on | Owns |
|---|---|---|---|
| 0 | `ar_theme` | `web`, `web_responsive` (OCA) | Arabic-first look, per-user dark mode, login page |
| 0 | `ar_expense_approval` | `mail` | Finance's approval of totals, with no individual salary visible |
| 0 | `ar_view_only` | `web` | A role that reads every app and changes nothing |
| 1 | `ar_hr` | `hr`, `mail`, `auth_password_policy` | Employees, branches, grades, roles, record rules, the org chart |
| 2 | `ar_attendance` | `ar_hr`, `hr_attendance` | Terminals, punches, shifts, rosters, the day's judgement, overtime, month close |
| 2 | `ar_travel` | `ar_hr` | Travel and transfer allowances, approved before the trip |
| 2 | `ar_recruitment` | `ar_hr`, `hr_recruitment`, `website_hr_recruitment` | Careers site, pipeline, interviews, employment form |
| 3 | `ar_leave` | `ar_attendance`, `hr_holidays` | Leave types, balances, routing, absence review |
| 3 | `ar_branch_management` | `ar_attendance` | One company per branch, branch-scoped rules |
| 4 | `ar_payroll` | the above + OCA `payroll` | Salary structure, advances, penalties, payslips, runs, settlements |
| 5 | `retail_dashboard` | `ar_payroll`, `ar_recruitment` | Management home, figures by branch |
| 6 | `retail_attendance_analytics` | `retail_dashboard` | Charts and branch reports for attendance and payroll |
| 6 | `retail_insights` | `retail_dashboard` | Morning brief, monthly report, anomaly rules |
| 6 | `retail_reports` | `retail_dashboard` | Every printable report on one layout (PDF, DOCX, XLSX) |
| 6 | `retail_smart_sales` | `ar_branch_management` | Sales analytics on the POS mirror, Zaki advisor, market prices |
| 6 | `retail_activity`, `retail_guide` | `retail_dashboard` | Usage audit for the owner; the HR handbook inside the system |

**The direction of a dependency is a security decision, not only an ordering.** `ar_payroll`
depends on `ar_expense_approval` and never the reverse: if it were reversed, anyone who can reach
expense approvals would have a path into payroll.

### Extension hooks

| Hook | Defined in | Extended by | Answers |
|---|---|---|---|
| `_retail_exit_checks()` | `ar_hr` | `ar_attendance`, `ar_leave`, `ar_payroll` | What must be settled before an employee leaves |
| `_retail_overtime_restamp_excluded()` | `ar_attendance` | `ar_payroll` | Overtime already paid on a confirmed payslip must not move |
| `_cron_build_days()` | `ar_attendance` | `ar_leave` | After days are built: open absence reviews |
| `_retail_unpayable_reason()` | `ar_payroll` | – | Why an employee cannot get a payslip (no contract, wage or insurance) |

Single sources of truth, never re-implemented: `_retail_financial_month()` (the 21st-to-20th
payroll month), `_retail_subtree()` (a branch and its sections), `_retail_cycle_daily_rate()`
(daily wage), `_retail_branch_decider()` (who decides for an employee).

## 2. From fingerprint to net pay

| # | Step | Model |
|---|---|---|
| 1 | The branch agent posts punches to `POST /retail/attendance/agent/v1/punches` with its own key | `retail.attendance.punch` |
| 2 | Terminal number → employee, by terminal **and** number (never the number alone) | `retail.device.enrolment` |
| 3 | Punches are paired on the **shift day**: a night shift belongs to the day it started | `hr.attendance` |
| 4 | The expected shift comes from the weekly roster or the branch's fixed policy | `retail.shift.roster`, `retail.branch.policy` |
| 5 | **The day's judgement:** on time, permission, warning, quarter or half day, absence, missed punch, review, leave or mission | `retail.attendance.day` |
| 6 | Permissions (240 minutes a month), missions, approved leave and absence reviews change the judgement | `ar_attendance`, `ar_leave` |
| 7 | Overtime in whole hours, approved by the General Manager | `hr.attendance` |
| 8 | **Month close** freezes the judgements – a user action, never a cron | `retail.attendance.month.close` |
| 9 | Advances and deductions: the branch accountant records, HR approves, the GM signs above a ceiling | `retail.salary.charge` |
| 10 | **Payslip:** rules read figures computed on `hr.payslip`; every line opens the records behind it | `hr.payslip` |
| 11 | Payroll run for one financial month: says who was left out and why; "confirm all" | `hr.payslip.run` |
| 12 | Monthly summary and Finance approval | `retail.payroll.summary`, `retail.expense.approval` |
| 13 | Departure or resignation, then the final settlement | `retail.final.settlement` |

Each payslip line carries the legal text it is based on (`retail_payroll_law.py`). A new money
figure is not merged without its legal reference.

## 3. Sales intelligence

```
True5 (SQL Server, at the head office)
   │  a full .bak every 4 hours
   ▼
pos_sync_agent (scheduled, every 15 minutes)
   1. new backup? wait until its size settles, RESTORE VERIFYONLY
   2. RESTORE into a snapshot database (refused by name if it is the live one)
   3. digest the last 7 days per day × branch; only changed days are sent
   4. controls before writing: shift totals, line totals, payments, stores, items
   5. each day replaced in one transaction, then read back and compared
   ▼
retail_sales (PostgreSQL, separate from Odoo's database)
   │  read-only user for Odoo, write user for the agent only
   ▼
retail_smart_sales (Odoo)  –  25 pages, every figure opens its rows, Zaki advisor
```

Why a separate database: millions of sale lines do not slow down HR or its backups, and the mirror
can be dropped and rebuilt without touching Odoo. Money is `numeric(19,5)` as in the source; floats
are not used for money anywhere.

**Zaki** is rule-based on purpose. Each rule reads one page's figures, compares them with the same
branch's own history, and writes a sentence that links to the records. There is no external model
and no API key: no sales or employee data leaves the server, and every recommendation can be traced.

## 4. Security model

| Group | Sees |
|---|---|
| HR officer | Every branch; runs payroll |
| Team leader | Direct reports |
| Branch accountant | Records advances and deductions for their branch |
| Operations manager | Approves overtime |
| General Manager | Signs advances above the ceiling |
| Finance manager | Reads individual payroll |
| Expense approver | Totals only, never an individual figure – a separate group on purpose |
| View only | Every app, no write |

Branch separation is two layers: each branch is a `res.company`, and record rules on top use
`user._retail_managed_department_ids()` (always `in ...ids`, never `= user.x.id`).

Separation of duties is checked in code against the acting user, not only hidden in the view: one
person may legitimately hold two roles, so the proposer is compared with `env.uid`, and every
"reset to draft" clears the proposer.

## 5. Delivery

| Stage | What runs |
|---|---|
| Pull request | Static checks (`tools/checks.py`), agent tests, Semgrep, pip-audit, gitleaks, the Odoo suite in six parallel shards, `.pot` files compared with the code |
| Staging | A copy of production; migrations run there first |
| Production | `-u` with workers and crons stopped, then verified by reading the data back |

Schema changes ship as `pre-`/`post-` migration scripts with the manifest version moved in the same
commit (Odoo skips a script below the installed version without a word).
