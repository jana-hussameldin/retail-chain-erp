"""Product families: items that are the same product in different pack sizes.

A carton (كرتونة) gets a promotion, is opened and sold piece by piece. The carton shows as
"stagnant" when in reality its contents were sold. Families group these items together so the
stagnant page can tell the difference, and a drill on one item can show the rest of its family.

THE PACK IS READ FROM THE NAME
True5 holds a unit factor for every code, but the chain types 1 for every item, so the pack is read from the item's name as the buyers type it: «لبن جهينة لتر» and are one milk, the carton holds six and is
opened and sold a bottle at a time. Read in this order:
    (24+2)×12 26 packs of 12, the 2 free: 312 pieces; «(24+2)×12 جم» is 26 pieces of 12 g
    7×16, 24*12 7 boxes of 16: 112 pieces; «6 × 200 مل» and «1 لتر × 6» are 6 pieces of a size
    × 6 six of what the name says
    كرتونة 24 a carton of 24; «كرتونة» alone is a carton the administrator counts
    دستة 12
A unit factor above 1, where True5 has one, wins over the name. What is left of the name once the
pack is out -- the size of one piece included, «330 مل» is not «1 لتر» -- is the product.

A family is two items or more of one product in two pack sizes or more. Thirty cuts of meat that
all end in "بلدي وزن" have no pack and are not a family. Two ways in:
1. Every member's barcode shares its first 8 digits (the maker's prefix): counted at once.
2. The same product in one department without the barcode: a guess, kept for the administrator to
   approve on the families screen (retail.sales.family, keyed by `family_key`), where the members
   and the pieces in each can be corrected by hand.
Within a family, the item that holds the most pieces is the pack.
"""
import re
from collections import defaultdict

_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫', '01234567890123456789.')
_LETTERS = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ة': 'ه', 'ى': 'ي'})

# A unit of size, spelled every way the buyers type it, and the one spelling the product is read in.
_UNITS = {
    'مل': 'مل', 'مللي': 'مل', 'ملي': 'مل', 'ml': 'مل',
    'لتر': 'لتر', 'لتره': 'لتر', 'لترات': 'لتر', 'ل': 'لتر', 'l': 'لتر', 'lt': 'لتر', 'ltr': 'لتر',
    'جم': 'جم', 'جرام': 'جم', 'جرامات': 'جم', 'غرام': 'جم', 'غم': 'جم', 'ج': 'جم', 'g': 'جم', 'gm': 'جم', 'gr': 'جم',
    'كجم': 'كجم', 'كيلو': 'كجم', 'كج': 'كجم', 'ك': 'كجم', 'kg': 'كجم',
}
# The words that name a pack; the number after one, when it is not a size, is the pieces in it.
_PACKS = {'كرتونه', 'كرتون', 'كرتنه', 'كرتونة', 'شرنك', 'علبه', 'علبة', 'باكت', 'باكيت', 'باك', 'عبوه', 'عبوة',
          'صندوق', 'طبق', 'شوال', 'جوال', 'بالته', 'pack', 'box', 'ctn'}
_DOZEN = {'دسته', 'دستة', 'درزن'}
# The words that say it is one piece, and those that say how it is sold, not what it is.
_PIECE = {'قطعه', 'قطعة', 'حبه', 'حبة', 'فرط', 'سائب', 'وزن', 'بالوزن'}
# An item sold by weight is weighed, never a piece of a carton: «بطاطس وزن» and its tray are no
# family.
_LOOSE = {'وزن', 'بالوزن', 'فرط', 'سائب'}
# «60*70سم» is a size in centimetres, not 4,200 pieces.
_DIMENSION = re.compile(r'(\d+(?:\.\d+)?) × (\d+(?:\.\d+)?)\s*(سم|مم|متر|cm|mm)(?![\w])', re.IGNORECASE)

_U = '|'.join(sorted((re.escape(u) for u in _UNITS), key=len, reverse=True))
_NUM = r'\d+(?:\.\d+)?'
# A unit is a whole word: «ل» in «لبن» is not a litre.
_UNIT_AFTER = rf'\s*(?:{_U})(?![\w])'
_FREE = re.compile(rf'\(\s*(\d+)\s*\+\s*(\d+)\s*\)\s*×\s*({_NUM})({_UNIT_AFTER})?', re.IGNORECASE)
_TIMES_RE = re.compile(rf'({_NUM})({_UNIT_AFTER})?\s*×\s*({_NUM})({_UNIT_AFTER})?', re.IGNORECASE)
# More pieces than any pack holds is a code typed in the name, not a count.
MAX_PIECES = 10000
# «70*90» with no unit is a size too: a pack of packs has one small side (24×12, 48×3).
MAX_PER_SIDE = 48
_TIMES_ALONE = re.compile(rf'×\s*(\d+)(?!\s*(?:{_U})(?![\w]))(?![\d.])', re.IGNORECASE)


def _prepared(name):
    """The name with Eastern digits, the times sign and spacing made one spelling."""
    text = (name or '').translate(_DIGITS).replace('\u200f', ' ')
    text = re.sub(r'\s*[×*✕]\s*', ' × ', text)
    # A Latin x is the times sign only as a word of its own or between figures: «box 12» is a box.
    text = re.sub(r'(?:(?<=\s)|(?<=[\d)]))[xX](?=\s*[\d(])', ' × ', text)
    text = _DIMENSION.sub(r'\1·\2\3', text)
    # «330مل» and «مل330» are a number and a word.
    text = re.sub(r'(\d)([^\W\d_])', r'\1 \2', text)
    text = re.sub(r'([^\W\d_])(\d)', r'\1 \2', text)
    return ' '.join(text.split())


def _int(number):
    value = float(number)
    return int(value) if value.is_integer() else None


def read_pack(name):
    """(product, pieces, pack): what an item is, how many pieces it holds and the pack as the name
    states it. `pieces` is 1 for one piece and None for a pack the name does not count."""
    text = _prepared(name)
    pieces, said = 1, []
    found = _FREE.search(text)
    if found:
        paid, free, each, unit = found.groups()
        count = int(paid) + int(free)
        if unit:
            pieces, keep = count, f'{each}{unit}'
        else:
            pieces, keep = (count * _int(each) if _int(each) else None), ''
        said.append(found.group(0))
        text = text[:found.start()] + f' {keep} ' + text[found.end():]
    else:
        found = _TIMES_RE.search(text)
        if found:
            a, unit_a, b, unit_b = found.groups()
            keep = None
            if unit_a and not unit_b and _int(b):
                pieces, keep = _int(b), f'{a}{unit_a}'
            elif unit_b and not unit_a and _int(a):
                pieces, keep = _int(a), f'{b}{unit_b}'
            elif not unit_a and not unit_b and _int(a) and _int(b) and min(_int(a), _int(b)) <= MAX_PER_SIDE:
                pieces, keep = _int(a) * _int(b), ''
            if keep is not None:
                said.append(found.group(0))
                text = text[:found.start()] + f' {keep} ' + text[found.end():]
        else:
            found = _TIMES_ALONE.search(text)
            if found:
                pieces = int(found.group(1))
                said.append(found.group(0))
                text = text[:found.start()] + ' ' + text[found.end():]

    words, packed = text.split(), False
    out = []
    i = 0
    while i < len(words):
        word = words[i].strip('()/-.,،').translate(_LETTERS).lower()
        following = words[i + 1] if i + 1 < len(words) else ''
        after = words[i + 2].strip('()/-.,،').lower() if i + 2 < len(words) else ''
        if word in _PACKS:
            packed = True
            said.insert(0, words[i])
            # «كرتونة 24» holds 24; «كرتونة 1 لتر» is a carton of litres the name does not count.
            if re.fullmatch(r'\d+', following) and after not in _UNITS:
                if pieces == 1:
                    pieces = int(following)
                said.append(following)
                i += 1
            elif pieces == 1:
                pieces = None
        elif word in _DOZEN:
            packed = True
            said.insert(0, words[i])
            if pieces == 1:
                pieces = 12
        elif word in _PIECE:
            pass
        elif word:
            out.append(word)
        i += 1
    if pieces is not None and not 0 < pieces <= MAX_PIECES:
        pieces = None
    return _product(out), pieces, ' '.join(said) if (said or packed) else ''


def _product(words):
    """The words left once the pack is out, one spelling each: the size of one piece with them, and a
    «1» before a unit dropped, so «لبن جهينة 1 لتر» and «لبن جهينة لتر» are one product."""
    out = []
    for i, word in enumerate(words):
        if word in _UNITS:
            if out and out[-1] == '1':
                out.pop()
            out.append(_UNITS[word])
        elif word not in ('×', '+', '-', '/'):
            out.append(word)
    return ' '.join(out)


# True5's units an item is weighed in.
_WEIGHED_UNITS = {'وزن', 'كيلو', 'كجم', 'كيلوجرام', 'كج', 'kg'}


def _words(text):
    """The words of a name, «وزن/المراعي» two of them."""
    return {w.translate(_LETTERS) for w in re.findall(r'[^\W\d_]+', text or '')}


def sold_loose(name, dept=None, unit=None):
    """Whether the item is weighed: its name says so, or its department does, or True5 sells it in the kilo. Such an item is in no family."""
    loose = {w.translate(_LETTERS) for w in _LOOSE}
    return bool(_words(name) & loose or _words(dept) & loose
                or (unit or '').strip().lower() in _WEIGHED_UNITS)


def build_families(cur):
    """Group items into families. Returns {family_id: [member_dict, ...]}.

    Each member: {'item_id', 'name', 'code', 'is_pack', 'factor', 'dept_id', 'unit_factor', 'match',
    'pack'}: `factor` the pieces of the family's smallest member it holds (0 when the name does not
    say), `pack` the pack as the name states it, `match` 'barcode' or 'name', the same for every
    member of a family. family_id is an int starting at 1. Only families with 2+ members are returned.
    """
    cur.execute("""
        SELECT i.item_id, i.name, i.dept_id, ic.code, ic.unit_factor, d.name, u.name
        FROM item i
        LEFT JOIN item_code ic ON ic.item_id = i.item_id AND ic.code_type = 0
        LEFT JOIN item_class d ON d.level = 'dept' AND d.class_id = i.dept_id
        LEFT JOIN unit u ON u.unit_id = ic.unit_id
    """)
    items = {}
    for item_id, name, dept_id, code, unit_factor, dept, unit in cur.fetchall():
        existing = items.get(item_id)
        if existing is None or (code and not existing.get('code')):
            items[item_id] = {
                'item_id': item_id, 'name': (name or '').strip(), 'dept_id': dept_id,
                'code': (code or '').strip() or None, 'unit_factor': float(unit_factor or 1),
                'weighed': sold_loose(name, dept, unit),
            }
    if not items:
        return {}

    by_product = defaultdict(list)
    for info in items.values():
        product, pieces, pack = read_pack(info['name'])
        # True5's own count wins where it has one.
        if 1 < info['unit_factor'] <= MAX_PIECES and info['unit_factor'].is_integer():
            pieces = int(info['unit_factor'])
        info.update(pieces=pieces, pack=pack)
        if product and not info['weighed']:
            by_product[product].append(info)

    def prefix(info):
        digits = ''.join(c for c in info['code'] or '' if c.isdigit())
        return digits[:8] if len(digits) >= 8 else None

    def two_sizes(group):
        """Two pack sizes, every counted one a whole number of the smallest: a carton holds its pieces.
        Diapers of 24×4, 52×2 and 58×3 are three packs, none a piece of another."""
        known = [m['pieces'] for m in group if m['pieces'] is not None]
        if len({m['pieces'] for m in group}) < 2 or not known:
            return False
        smallest = min(known)
        return all(p % smallest == 0 for p in known)

    found = []
    for group in by_product.values():
        if len(group) < 2 or not two_sizes(group):
            continue
        prefixes = {prefix(m) for m in group}
        if len(prefixes) == 1 and None not in prefixes:
            found.append(('barcode', group))
            continue
        by_dept = defaultdict(list)
        for m in group:
            by_dept[m['dept_id']].append(m)
        found += [('name', same) for same in by_dept.values() if len(same) >= 2 and two_sizes(same)]

    result = {}
    for family_id, (match, group) in enumerate(found, start=1):
        smallest = min(m['pieces'] for m in group if m['pieces'] is not None)
        members = []
        for m in group:
            pieces = m['pieces']
            factor = 0 if pieces is None else (pieces // smallest if pieces % smallest == 0 else pieces)
            members.append({
                'item_id': m['item_id'], 'name': m['name'], 'code': m['code'],
                'is_pack': pieces is None or pieces > smallest, 'factor': factor,
                'dept_id': m['dept_id'], 'unit_factor': m['unit_factor'], 'match': match, 'pack': m['pack'],
            })
        result[family_id] = members
    return result


def family_key(members):
    """The family's item ids, sorted: what a decision on it is kept under. The ids are True5's and
    do not change between syncs, while the family number does; a family that gains or loses an item
    is another family, and is decided again."""
    return ','.join(str(i) for i in sorted(m['item_id'] for m in members))


def item_to_family(families):
    """Invert families into {item_id: family_id}."""
    return {m['item_id']: fid for fid, members in families.items() for m in members}
