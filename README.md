# Retail Chain ERP · Odoo 19

An HR, payroll and sales intelligence platform for a supermarket chain of nine branches and a head
office, built on Odoo 19 Community. It runs in production for 200+ employees.

**Author:** Jana Hussam · [Portfolio](https://jana-hussameldin.github.io) · [LinkedIn](https://linkedin.com/in/jana-hussam-b61023261)

> This is a showcase copy. The client's name, people, addresses and figures were replaced with
> invented ones, the production configuration was left out, and every screen below runs on a
> demo database.

![Management dashboard](docs/screenshots/dashboard.webp)

| | |
|---|---|
| ![Smart Sales owner board](docs/screenshots/sales.webp) | ![Zaki advisor](docs/screenshots/zaki.webp) |
| Smart Sales: the owner's board, every figure opens its rows | Zaki: the day's decisions, each with its evidence |
| ![Payslip](docs/screenshots/payslip.webp) | ![Attendance overview](docs/screenshots/overview.webp) |
| Payslip: each line opens the records it came from | Attendance overview for the whole chain |
| ![Morning brief](docs/screenshots/brief.webp) | ![My tasks](docs/screenshots/tasks.webp) |
| The General Manager's morning brief | My tasks: every approval waiting on me |
| ![Profit and margin](docs/screenshots/sales-profit.webp) | ![Reorder](docs/screenshots/sales-reorder.webp) |
| Smart Sales: profit and margin by branch | Smart Sales: what runs out next, by branch |
| ![Stock](docs/screenshots/sales-stock.webp) | ![Hours](docs/screenshots/sales-hours.webp) |
| Smart Sales: stock at cost in every branch | Smart Sales: the rush hour by hour |

---

## What it does

| Area | What the business gets |
|---|---|
| **Attendance** | Fingerprint terminals in every branch feed Odoo through a small agent that keeps working when the internet drops. Shifts, rosters, lateness, permissions, missions and overtime are judged per day by one engine. |
| **Payroll** | Egyptian payroll on OCA `payroll`: tax, social insurance, overtime, advances, penalties, end-of-service. Every payslip line opens the records it was computed from. Confirmation went from about 15 minutes to 44 seconds. |
| **Approvals** | Two-level approval for payroll, advances and settlements. Finance approves totals without seeing individual salaries. |
| **Multi-branch security** | Each branch is its own company, with record rules on top. A branch manager sees one branch; HR sees all; nobody else sees salaries. |
| **Sales intelligence** | A verified mirror of the chain's legacy POS (True5 on SQL Server) in PostgreSQL, 25 drill-down analytics pages, and *Zaki*, an explainable advisor that ranks what needs a person today. |
| **Market prices** | A price agent that reads competitors' public product pages and matches them to the chain's own items. |
| **Management reporting** | A morning brief for the General Manager with the day's anomalies, a monthly report, and 20+ printable reports in Arabic and English. |
| **Recruitment** | A bilingual careers site, an 8-stage pipeline, interview scheduling and the employment form. |

## Security by design

Salaries, national IDs and a whole chain's sales live here, so access is enforced in layers and
tested by signing in as each role.

| | |
|---|---|
| Security groups | 34 |
| Record rules | 128 (company isolation per branch + department rules on top) |
| Model access lines | 658 |
| Field-level restrictions | 387 salary, bank, ID and insurance fields |
| Security test files | 22 |

- **Branch isolation in two layers:** every branch is its own company, and record rules limit
  managers to the departments they manage.
- **Separation of duties in code:** the person who proposes a figure cannot approve it, checked
  against the acting user; Finance approves totals without seeing any individual salary.
- **Server-side filtering:** analytics pages and their Excel exports drop cost, margin and stock
  for roles that may not see them before the page is built.
- **Sign-in protection:** database-backed lockout per account and per network, Nginx rate limits,
  fail2ban, no password-reset enumeration.
- **Branch agents:** a separate key per terminal compared in constant time, identical answers for
  unknown and wrong keys, and Ed25519-signed self-updates.

Full design: [docs/SECURITY.md](docs/SECURITY.md).

## Numbers

| | |
|---|---|
| Custom modules | 17 |
| Models | 230+ |
| Python (modules) | ~88,000 lines |
| Automated tests | 4,300+ test methods, run on every pull request |
| Data migrations | 68 |
| Arabic translations | 9,700+ strings, checked against the code in CI |

## Architecture in one picture

```
 Branch PC (x9)                        Head office server                    Odoo 19
 ┌──────────────────┐   HTTPS push     ┌────────────────────────┐            ┌─────────────────────────────┐
 │ attendance_agent │ ───────────────▶ │ /retail/attendance/... │ ─────────▶ │ ar_attendance               │
 │ spool on disk    │  signed updates  │  key per agent         │            │  punch → day → month close  │
 └──────────────────┘ ◀─────────────── └────────────────────────┘            │ ar_payroll (OCA payroll)    │
                                                                             │  payslip → run → approval   │
 POS server                                                                  │ ar_hr · ar_leave · ar_travel│
 ┌──────────────────┐  restore .bak    ┌────────────────────────┐  read-only │ retail_smart_sales          │
 │ True5 backups    │ ───────────────▶ │ pos_sync_agent         │ ─────────▶ │  25 pages + Zaki advisor    │
 │ every 4 hours    │  verify + diff   │  controls, 7-day digest│  sales DB  │ retail_insights (brief)     │
 └──────────────────┘                  └────────────────────────┘            └─────────────────────────────┘
```

Modules depend downwards only. A lower layer never imports a higher one; when it needs an answer
from above it defines an empty hook that the higher module overrides.

| Layer | Modules |
|---|---|
| 0 | `ar_theme`, `ar_expense_approval`, `ar_view_only` |
| 1 | `ar_hr` – employees, branches, roles, record rules |
| 2 | `ar_attendance`, `ar_travel`, `ar_recruitment` |
| 3 | `ar_leave`, `ar_branch_management` |
| 4 | `ar_payroll` |
| 5+ | `retail_dashboard`, `retail_attendance_analytics`, `retail_insights`, `retail_reports`, `retail_smart_sales`, `retail_activity`, `retail_guide` |

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Run it

Docker:

```bash
cd deploy
git clone --depth 1 -b 19.0 https://github.com/OCA/payroll.git oca/payroll
git clone --depth 1 -b 19.0 https://github.com/OCA/web.git oca/web
cp .env.example .env && cp odoo.conf.example odoo.conf      # set the passwords, drop dbfilter/db_name
docker compose up -d                                       # Odoo 19 + PostgreSQL 16
docker compose exec odoo odoo -d retail_demo --without-demo=all --stop-after-init \
  -i ar_hr,ar_attendance,ar_payroll,ar_leave,ar_recruitment,retail_dashboard,retail_insights,retail_reports
docker compose exec -T odoo odoo shell -d retail_demo < demo/seed_demo.py   # invented company, 120 people
```

Or a local checkout of Odoo 19 with `addons`, OCA `payroll` and OCA `web` (for `web_responsive`) on
the addons path. Then open http://localhost:8069.

Tests:

```bash
odoo-bin -d test -i ar_hr,ar_attendance,ar_payroll --test-enable --test-tags /ar_payroll --stop-after-init
```

## Repository

```
addons/          17 Odoo modules
agents/          attendance_agent (branch PCs), pos_sync_agent (POS mirror), market_agent (prices)
deploy/          Dockerfile, compose, nginx, backup and health check, demo seed
tools/           static checks run in CI, demo data generators
docs/            architecture, implementation guide, case study, screenshots
.github/         CI: static checks, agent tests, security scan, Odoo test suite in shards
```

## Documents

- [Technical case study (PDF)](docs/Retail_Chain_ERP_Case_Study.pdf): problems, decisions and results
- [Architecture](docs/ARCHITECTURE.md): modules, data flow, security model
- [Implementation guide](docs/IMPLEMENTATION.md): how the project was delivered, phase by phase
- [Security design](docs/SECURITY.md): threat model, roles, record rules, field restrictions, how it is tested
- [Engineering notes](docs/ENGINEERING_NOTES.md): Odoo 19 behaviours that fail silently, and how this codebase guards against them

## License

LGPL-3, as declared in each module's manifest.
