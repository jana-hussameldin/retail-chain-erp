"""A made-up chain of 9 branches over 75 days in a sales mirror of its own, to see the Smart Sales
screens full of figures on a local database. Never point it at a real mirror: it drops the database
it is given and builds it again.

    python tools/smart_sales_demo_mirror.py gss_demo # then RETAIL_SALES_DSN="dbname=gss_demo ..."
    python tools/smart_sales_demo_mirror.py gss_big --big # a year, ~1.2M sale lines, ~9,700 items:
                                                          # production's size, to measure speed on
    and «اقرا المخازن من True5» in Settings links its stores to the branches whose names they carry.

Edit BR to the names of the local database's branches.
"""
import math, random, re, sys
from datetime import date, datetime, timedelta
from pathlib import Path
import psycopg2
from psycopg2.extras import execute_values

AGENT = Path(__file__).resolve().parents[1] / 'agents' / 'pos_sync_agent'
sys.path.insert(0, str(AGENT))
import sink

BIG = '--big' in sys.argv
args = [a for a in sys.argv[1:] if a != '--big']
DB = args[0] if args else 'gss_demo'
if DB in ('retail_sales', 'true5', 'true5_snapshot'):
    sys.exit('refusing to rebuild a real mirror: give a database of its own')
DSN = f"dbname={DB} user=odoo password=odoo host=localhost"
random.seed(7)
adm = psycopg2.connect("dbname=postgres user=odoo password=odoo host=localhost"); adm.autocommit = True
adm.cursor().execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)'); adm.cursor().execute(f'CREATE DATABASE "{DB}"'); adm.close()
cnx = psycopg2.connect(DSN); cur = cnx.cursor()
for st in re.sub(r'--[^\n]*', '', (AGENT / 'schema.sql').read_text()).split(';'):
    if st.strip():
        cur.execute(st)

BR = ["المعادي", "مدينة نصر", "شبرا", "زايد الجديدة", "الكوربة", "الجيزة", "الدقي", "دار السعادة", "شيراتون"]
STORES = list(range(2, 11))
WEIGHT = {s: w for s, w in zip(STORES, [1.25, 1.3, 1.05, .8, 1.1, .95, 1.0, .85, .9])}
execute_values(cur, "INSERT INTO store (sto_id, name, branch_id) VALUES %s", [(s, f"مخزن {b}", 1) for s, b in zip(STORES, BR)])
execute_values(cur, "INSERT INTO safe (safe_id, name, safe_type, sto_id) VALUES %s", [(s, f"خزينة {b}", 1, s) for s, b in zip(STORES, BR)])

DEPTS = [("ألبان", 1), ("جزارة وزن", 1), ("خضار وفاكهة", 1), ("مشروبات", 2), ("منظفات", 3), ("حلويات", 2),
         ("مخبوزات", 1), ("أرز ومكرونة", 2), ("شيبسي وسناكس", 2), ("عناية شخصية", 3), ("مجمدات", 1), ("بقالة جافة", 2)]
SECTORS = [(1, "طازج"), (2, "غذائي"), (3, "غير غذائي")]
SUPP = ["أبو يوسف للألبان", "جهينة", "بيبسيكو", "السكر والتقطير", "أرما للزيوت", "بروكتر", "إيديتا", "شركة ريفا", "خير الريف", "الضحى"]
execute_values(cur, "INSERT INTO supplier VALUES %s", [(i + 40, n, 1) for i, n in enumerate(SUPP)])
classes = [('sector', i, str(i), n) for i, n in SECTORS] + [('dept', 100 + i, str(100 + i), n) for i, (n, _) in enumerate(DEPTS)]
NAMES = {
    "ألبان": ["لبن جهينة كامل 1 لتر", "زبادي جهينة 105ج", "جبنة دومتي 500ج", "لبن المراعي 1 لتر", "جبنة رومي وزن", "زبدة لورباك 200ج", "قشطة بريزيدون"],
    "جزارة وزن": ["فراخ بيضاء كيلو", "لحمة كندوز كيلو", "كفتة كيلو", "صدور فراخ كيلو", "سجق كيلو"],
    "خضار وفاكهة": ["طماطم كيلو", "بطاطس كيلو", "موز كيلو", "بصل كيلو", "تفاح أحمر كيلو", "خيار كيلو"],
    "مشروبات": ["بيبسي كان 330مل", "مياه نستله 1.5 لتر", "عصير جهينة مانجو", "سفن أب 1 لتر", "ريد بول", "شاي ليبتون 100 فتلة"],
    "منظفات": ["بريل 1 لتر", "أريال 2.5 كيلو", "كلوركس 1 لتر", "معطر جو جلايد", "فيري ليمون"],
    "حلويات": ["شيكولاتة جالاكسي", "كيك تودو", "بسكويت أولكر", "مولتو", "كادبوري ديري ميلك"],
    "مخبوزات": ["عيش فينو 5 قطع", "توست بيتي", "عيش بلدي 5 أرغفة", "كرواسون"],
    "أرز ومكرونة": ["أرز الضحى 5 كيلو", "مكرونة اسباجتي 400ج", "أرز الضحى 1 كيلو", "مكرونة ريجينا"],
    "شيبسي وسناكس": ["شيبسي عائلي", "دوريتوس", "بوب كورن", "تايجر"],
    "عناية شخصية": ["شامبو هيد آند شولدرز", "صابون لوكس", "معجون سيجنال", "بامبرز مقاس 4"],
    "مجمدات": ["ريفا بطاطس 1 كيلو", "ريفا خضار مشكل", "خير الريف بسلة", "ريفا ملوخية", "خير الريف فراولة"],
    "بقالة جافة": ["سكر الأسرة 1 كيلو", "زيت كريستال 800مل", "زيت عافية 2.2 لتر", "عدس أصفر كيلو", "فول مدمس علبة"],
}
items = []  # id, name, dept_index, price, cost, popularity, supplier
iid = 1000
for di, (dn, sec) in enumerate(DEPTS):
    margin = [.2, .14, .28, .19, .24, .31, .35, .12, .27, .26, .18, .15][di]
    for k, n in enumerate(NAMES[dn]):
        price = round(random.uniform(12, 160) if dn != "جزارة وزن" else random.uniform(180, 420), 1)
        supp = 47 if "ريفا" in n else 48 if "خير الريف" in n else 40 + (di % 7)
        items.append((iid, n, di, price, round(price * (1 - margin * random.uniform(.8, 1.2)), 2), random.paretovariate(1.6), supp))
        classes.append(('category', 5000 + iid, str(5000 + iid), dn + " " + str(k % 3)))
        iid += 1
    # Production carries thousands of items: --big fills each department to ~800 with a long tail.
    for k in range(800 if BIG else 0):
        price = round(random.uniform(8, 220), 1)
        items.append((iid, f"{dn} صنف {k}", di, price, round(price * (1 - margin * random.uniform(.8, 1.2)), 2),
                      random.paretovariate(2.2) * .05, 40 + (k % 10)))
        classes.append(('category', 5000 + iid, str(5000 + iid), dn + " " + str(k % 7)))
        iid += 1
execute_values(cur, "INSERT INTO item_class VALUES %s", classes)
execute_values(cur, "INSERT INTO item (item_id, name, sector_id, dept_id, category_id, supplier_id, status, deleted) VALUES %s",
               [(i, n, DEPTS[d][1], 100 + d, 5000 + i, s, 1, 0) for i, n, d, p, c, w, s in items])
cur.execute("INSERT INTO unit VALUES (1, 'قطعة'), (2, 'كيلو'), (3, 'كرتونة')")
CASH = []
FIRST = ["مريم", "أحمد", "محمد", "سارة", "كريم", "هبة", "عمرو", "منى", "يوسف", "نورا", "خالد", "دينا", "مصطفى", "إيمان"]
LAST_ = ["حسن", "علي", "سعيد", "فؤاد", "رمضان", "عادل", "سامي"]
for s in STORES:
    for k in range(3):
        CASH.append((s * 10 + k, s))
execute_values(cur, "INSERT INTO cashier VALUES %s", [(u, f"{random.choice(FIRST)} {random.choice(LAST_)}") for u, s in CASH])
execute_values(cur, "INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES %s",
               [(i, i, 2 if d in (1, 2) else 1, p, datetime(2026, 7, 1), 0) for i, n, d, p, c, w, s in items])

START, LAST = (date(2025, 10, 15) if BIG else date(2026, 8, 1)), date(2026, 10, 14)
weights = [w for *_, w, s in items]
HOURS = list(range(8, 24)) + [0]
HW = [2 + 8 * math.exp(-((h if h else 24) - 20.5) ** 2 / 8) + 3 * math.exp(-(h - 13) ** 2 / 4) for h in HOURS]
inv, lines, pays, shifts = [], [], [], []
sth = ps = 0
day = START
while day <= LAST:
    month = f"{day:%y_%m}"
    dow = day.weekday()
    dayf = (1.35 if dow == 3 else 1.2 if dow == 4 else 1) * (1 + (day - START).days * .002)
    for s in STORES:
        for half in (0, 1):
            ps += 1
            calc = 0
            sid = ps
            n_inv = int((40 if BIG else 18) * WEIGHT[s] * dayf * random.uniform(.85, 1.15))
            cashier = s * 10 + half + (1 if (day.day % 3 == 0 and half) else 0)
            for _ in range(n_inv):
                sth += 1
                h = random.choices(HOURS[:9] if half == 0 else HOURS[9:], HW[:9] if half == 0 else HW[9:])[0]
                at = datetime.combine(day if h else day + timedelta(days=1), datetime.min.time()) + timedelta(hours=h, minutes=random.randint(0, 59))
                k = random.randint(1, 5)
                net = 0
                ret = random.random() < (.06 if cashier == 42 else .015)
                for ln, it in enumerate(random.choices(items, weights, k=k), 1):
                    i, n, d, p, c, w, sp = it
                    q = random.choice([1, 1, 1, 2, 3]) if d not in (1, 2) else round(random.uniform(.5, 2.5), 3)
                    paid = p * (.85 if random.random() < .04 else 1)
                    v = round(paid * q, 2)
                    net += v
                    lines.append((month, sth, ln, day, s, 17 if ret else 51, i, 2 if d in (1, 2) else 1, q, 1, p, c, 0, 0, 0, 0, v))
                inv.append((month, sth, 17 if ret else 51, 1, s, sid, cashier, str(sth), at, day, net, net, 0, 0, 0, 0))
                card = random.random() < .3
                pays.append((month, sth, 1, day, s, 17 if ret else 51, 1 if card else 0, -net if ret else net))
                calc += 0 if card else (-net if ret else net)
            short = 0 if random.random() > .05 else random.choice([50, 120, 200])
            open_ = day == LAST
            shifts.append((sid, s, datetime.combine(day, datetime.min.time()) + timedelta(hours=8 + half * 8), None,
                           2 if open_ else 1, None if open_ else calc, None if open_ else calc - short, day))
    day += timedelta(days=1)
execute_values(cur, "INSERT INTO shift (ps_id, safe_id, start_at, end_at, status, calc_cash, actual_cash, business_day) VALUES %s", shifts)
execute_values(cur, "INSERT INTO invoice (month, sth_id, doc_type, status, sto_id, ps_id, cashier_id, doc_no, sold_at, business_day, total_value, net_value, head_disc, line_disc, line_tax, head_tax) VALUES %s", inv, page_size=5000)
execute_values(cur, "INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, unit_id, qty, unit_factor, price, cost, disc_value, head_disc, tax_value, head_tax, net_value) VALUES %s", lines, page_size=5000)
execute_values(cur, "INSERT INTO payment (month, sth_id, line_no, business_day, sto_id, doc_type, pay_type, value) VALUES %s", pays, page_size=5000)
cur.execute("SELECT DISTINCT business_day, sto_id FROM invoice")
for d, s in cur.fetchall():
    for sql in sink._SUMMARIES:
        cur.execute(sql, (d, s) * (sql.count('%s') // 2))
print("sales", len(inv), len(lines))

docs, dlines = [], []
n = 0
day = START
while day <= LAST:
    month = f"{day:%y_%m}"
    for s in STORES:
        for _ in range(random.randint(0, 2)):
            n += 1
            it = random.choice(items)
            q = random.randint(20, 120)
            v = round(it[4] * q, 2)
            late = random.choice([0, 0, 0, 0, 1, 3]) + (2 if s == 4 else 0)
            docs.append((month, n, 2, 1, s, it[6], f"P{n}", datetime.combine(day, datetime.min.time()), day,
                         datetime.combine(day + timedelta(days=late), datetime.min.time()), 7, v, v, None))
            dlines.append((month, n, 1, day, s, 2, it[0], 1, q, 1, it[4], it[4], v, None))
        if random.random() < .15:
            n += 1
            it = random.choice(items); to = random.choice([x for x in STORES if x != s])
            v = round(it[4] * 10, 2)
            docs.append((month, n, 15, 99 if day < LAST - timedelta(days=5) or random.random() < .5 else 1, s, None, f"T{n}",
                         datetime.combine(day, datetime.min.time()), day, datetime.combine(day, datetime.min.time()), 7, v, v, None))
            dlines.append((month, n, 1, day, s, 15, it[0], 1, 10, 1, it[4], it[4], v, to))
    day += timedelta(days=1)
execute_values(cur, "INSERT INTO stock_doc (month, sth_id, doc_type, status, sto_id, supp_id, doc_no, doc_at, doc_day, entered_at, user_id, total_value, net_value, ref_id) VALUES %s", docs)
execute_values(cur, "INSERT INTO stock_doc_line (month, sth_id, line_no, doc_day, sto_id, doc_type, item_id, unit_id, qty, unit_factor, price, cost, net_value, to_sto) VALUES %s", dlines)
cur.execute("SELECT DISTINCT doc_day, sto_id FROM stock_doc")
for d, s in cur.fetchall():
    cur.execute(sink._DOC_SUMMARY, (d, s, d, s))

stock = []
for s in STORES:
    for i, nm, d, p, c, w, sp in items:
        speed = w * WEIGHT[s] * 2
        r = random.random()
        bal = round(speed * random.uniform(.3, 3) if r > .12 else (speed * random.uniform(8, 30) if r > .06 else -random.randint(1, 15)), 2)
        last_sale = datetime.combine(LAST - timedelta(days=random.choice([0, 0, 0, 1, 2, 40, 70, 100]) if r < .2 else 0), datetime.min.time())
        stock.append((s, i, bal, c if random.random() > .02 else 0, speed * 3, speed, speed * 10, c, last_sale, p, last_sale))
execute_values(cur, "INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, order_level, low_level, high_level, last_pur_price, last_pur_at, last_sale_price, last_sale_at) VALUES %s", stock)
cur.execute(sink._STOCK_DAY_SUMMARY, (LAST,))
cur.execute("INSERT INTO sync_run (status, finished_at) VALUES ('ok', now())")
cnx.commit()
print("ok", DB)
