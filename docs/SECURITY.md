# Security design

The system holds salaries, national IDs, attendance and the sales of a whole chain. Security was
designed in layers from the first module, and every layer has tests that sign in as the role and
try to cross the line.

| | |
|---|---|
| Security groups | 34 |
| Record rules | 128 |
| Model access lines | 658 |
| Field-level group restrictions | 387 |
| Dedicated security test files | 22, plus access checks inside most functional tests |

## 1. Threat model

| Who | What must not happen |
|---|---|
| An employee | See another person's salary, attendance or documents; change their own punches |
| A branch manager or accountant | See or act on another branch |
| HR | Approve its own payroll; give Finance's approval |
| Finance's approver | See an individual's pay while approving totals |
| Someone at a branch PC | Use the terminal's own key to write attendance into Odoo |
| Someone on the internet | Guess passwords, enumerate logins or terminals, reach the database manager |
| A compromised server | Push code that branch PCs will run |

## 2. Layers

### Network and sign-in
- Nginx rate limits per address for sign-in, the agent endpoint and job applications
  (`deploy/nginx/ratelimit.conf`); the database manager is blocked at the proxy and `list_db` is off.
- Account lockout counted **in the database, per account**, not in worker memory: ten failures from
  one network lock the account for that network only (so a known login cannot be used to lock the
  General Manager out), fifty failures from anywhere lock it everywhere. IPv6 is counted per /64.
  Every failure is kept for the admin's screen and logged for fail2ban
  (`addons/ar_hr/models/login_security.py`, `deploy/fail2ban/`).
- "Forgot your password" is off: it told anybody which logins exist. Password length is enforced by
  `auth_password_policy`.

### Branch agents
- Each terminal has its own **agent key**, separate from the terminal's comm key: whoever can read a
  terminal must not be able to write into attendance.
- Keys are compared in constant time (`compare_digest`); a terminal with no key configured refuses
  everything; an unknown serial and a wrong key return the identical response, so neither can be
  probed (`addons/ar_attendance/controllers/main.py`, `retail_biometric_device.py`).
- Agent updates are signed with **Ed25519**. The private key never reaches the server, so a
  compromised server can offer code but not code a branch PC will run
  (`agents/attendance_agent/sign_release.py`).

### Roles and model access
Every role is a group with its own access lines; menus are hidden, but the guarantee is the ACL and
the rule, never the menu.

| Role | Scope |
|---|---|
| HR officer | All branches, runs payroll |
| Team leader | Direct reports only |
| Branch accountant | Records deductions and advances for their branch |
| Operations manager | Approves overtime |
| General Manager | Signs advances above the ceiling |
| Finance manager | Reads individual payroll |
| Expense approver | Totals only, never an individual figure: a separate group on purpose |
| View only | Every app, no write anywhere (`ar_view_only`) |

### Record rules: two layers of branch isolation
1. **Companies:** each branch is a `res.company`; Odoo's company rule cuts across every model.
2. **Departments:** on top, rules keyed to `user._retail_managed_department_ids()` limit managers to
   the departments they manage, always written as `('department_id', 'in', ids)`, never
   `= user.x.id`, and with an explicit branch for records that have no department (a join on NULL
   would hide them even from the admin).

### Field-level protection
- Salary, bank, national ID and insurance fields carry `groups=`; 387 such restrictions.
- Fields Odoo delegates from `hr.version` are restricted on `hr.version` itself, so a second copy on
  `hr.employee` cannot leak them.
- A helper widens group-gated fields for the CEO group in one place instead of field by field
  (`addons/ar_hr/models/hr_version.py`).

### Server-side filtering of analytics
The sales pages strip what a role may not see **on the server**, before the page is built: cost,
margin and stock columns, drill-downs, and any advisor note that would point at a hidden figure.
Excel exports go through the same function, so they cannot carry more than the screen
(`addons/retail_smart_sales/models/core/access.py`).

### Separation of duties
- Checked in code against the acting user (`env.uid`), not only by hiding a button: one person may
  legitimately hold two roles, so the proposer of a figure cannot also approve it.
- Every "reset to draft" clears the proposer.
- Moving an approval to another role moves approve, refuse and reset together, and checks that the
  new approver can read what they approve.
- "Nobody holds this role yet" is reported differently from "you are not allowed", and the request
  waits; an empty approval level is never skipped.

### Payroll integrity
- A partial unique index stops the same month being confirmed twice by two users at once.
- Figures on a confirmed payslip are frozen at confirmation, before the state is written.
- `sudo()` is used only after an explicit permission check, and never to read employee data on the
  dashboards.

### Audit
`retail_activity` records who opened the system, from where and what they did, for the owner alone;
failed sign-ins are kept 90 days.

## 3. How it is tested

Security tests sign in as each role and assert on what the role can do, not on the configuration:

- open a form with its full field spec as the role (one unreadable field breaks the whole form);
- search and read across branches and expect zero rows, not an error the UI might swallow;
- call approval methods as the wrong person and expect refusal;
- post to the agent endpoint with a missing, wrong or another terminal's key and expect the same
  answer each time;
- check that no sales page, drill-down or export returns a hidden column.

Selected files: `test_one_branch_roles.py`, `test_hr_employee_record_rule.py`,
`test_hr_version_record_rule.py`, `test_unlinked_user_leak.py`, `test_punch_security.py`,
`test_login_security.py`, `test_role_privileges.py`, `test_combined_roles_read_all.py`,
`test_resignation_security.py`, `test_recruitment_access.py`.

In CI, Semgrep (Python and secrets rules), pip-audit and gitleaks run on every pull request.
