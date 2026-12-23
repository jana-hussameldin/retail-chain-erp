"""Which competitor product is which of ours, for the comparison with competitors' prices.

The prices themselves are collected outside Odoo (market_agent/) into retail_sales; this file
only decides what is the same product.

A BARCODE IS PROOF, A NAME IS A SUGGESTION
Two packs with the same barcode are the same product, and count at once. Without a barcode the name
only suggests: the candidates must state the same pack size (1 لتر = 1000 مل, 6 × 200 مل = 1200 مل)
and share words, and the suggestion counts only once the administrator approves it on the links
screen (retail.sales.market.link), the way a family matched by name does. A wrong link is the
one mistake here that would print a false «we are dearer» on the owner's screen, so nothing is
linked on similarity alone, and a name that states no size, or two, is never suggested.
"""
import re
from dataclasses import dataclass
from decimal import Decimal

# A competitor's price older than this, against the newest day of the backup, is shown as stale and
# left out of the comparison: a shelf price changes in a week.
STALE_DAYS = 7
# Suggestions below this share of words in common are not worth the administrator's time.
MIN_SIMILARITY = 0.34
# A suggestion this close (and of one brand, `other_brand`) is approved with the rest at one click.
CONFIDENT = 0.75
# How many of our items one competitor product is suggested against.
SUGGESTIONS = 3
# A barcode in True5's item_code is compared only when it looks like one: its short internal codes
# must never meet somebody else's.
BARCODE_SQL = "ic.code ~ '^[0-9]{8,14}$'"

_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')

# unit word -> (base, factor to the base). Longest spellings first: «مل» must not win over «مللي».
_UNITS = (
    (('مللي', 'ملي', 'مل', 'ml'), 'ml', Decimal(1)),
    (('لترات', 'لتر', 'liter', 'litre', 'ltr', 'lt', 'l'), 'ml', Decimal(1000)),
    (('كيلوجرام', 'كيلو', 'كجم', 'كغ', 'kg'), 'g', Decimal(1000)),
    (('جرام', 'جم', 'غرام', 'غم', 'gm', 'gr', 'g'), 'g', Decimal(1)),
    (('قطعه', 'قطعة', 'قطع', 'حبه', 'حبة', 'حبات', 'كيس', 'اكياس', 'رول', 'لفه', 'لفة', 'pcs', 'pc'),
     'pc', Decimal(1)),
)
# A lone «ل» or «ك» counts only right after a number: «2 ل» is two litres, «للشعر» is not a unit.
# «ج» alone never is: «شيبسي 22ج» is the price printed on the pack.
_SHORT = {'ل': ('ml', Decimal(1000)), 'ك': ('g', Decimal(1000))}
_WORDS = sorted(((w, base, f) for words, base, f in _UNITS for w in words), key=lambda t: -len(t[0]))
_LOOKUP = {w: (base, f) for w, base, f in _WORDS} | _SHORT
_UNIT_RE = '|'.join(re.escape(w) for w in [w for w, _b, _f in _WORDS] + list(_SHORT))
_NUM = r'\d+(?:[.٫]\d+)?'
_END = r'(?=$|[\s\-_/(),+×xX*])'
_SIZE = re.compile(rf'(?<![\w.])({_NUM})\s*({_UNIT_RE}){_END}', re.IGNORECASE)
_COUNT_BEFORE = re.compile(rf'(?<![\w.])(\d+)\s*[×xX*]\s*({_NUM})\s*({_UNIT_RE}){_END}', re.IGNORECASE)
_COUNT_AFTER = re.compile(rf'(?<![\w.])({_NUM})\s*({_UNIT_RE})\s*[×xX*]\s*(\d+)(?!\s*(?:{_UNIT_RE}))', re.IGNORECASE)

_DIACRITICS = re.compile('[ؗ-ًؚ-ْٰـ]')
_LETTERS = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ٱ': 'ا', 'ة': 'ه', 'ى': 'ي', 'ؤ': 'و', 'ئ': 'ي'})
_NOISE = re.compile(r'[^\w\s]|_')
# Words every grocery name carries, and the pack words: sharing them says nothing.
_STOP = frozenset({'عبوه', 'علبه', 'كيس', 'جديد', 'عرض', 'من', 'مع', 'في', 'كرتونه', 'كرتون', 'قطعه', 'حبه',
                   'pack', 'new', 'offer'})


@dataclass(frozen=True)
class PackSize:
    """`per_pack` in the base unit (ml, g or pieces), times `count` packs sold together."""
    per_pack: Decimal
    base: str
    count: int = 1

    @property
    def total(self):
        return self.per_pack * self.count

    def label(self):
        return f"{self.total.normalize():f} {self.base}"


def _amount(number, word):
    base, factor = _LOOKUP[word.lower()]
    return base, Decimal(number.replace('٫', '.')) * factor


def pack_size(text):
    """The one pack size `text` states, or None when it states none or more than one."""
    if not text:
        return None
    text = text.translate(_DIGITS)
    for pattern, num_at, word_at, count_at in ((_COUNT_BEFORE, 2, 3, 1), (_COUNT_AFTER, 1, 2, 3)):
        found = {(m.group(num_at), m.group(word_at).lower(), m.group(count_at)) for m in pattern.finditer(text)}
        if len(found) > 1:
            return None
        if found:
            number, word, count = found.pop()
            base, amount = _amount(number, word)
            return PackSize(amount, base, int(count))
    sizes = {_amount(m.group(1), m.group(2)) for m in _SIZE.finditer(text)}
    if len(sizes) != 1:
        return None
    base, amount = sizes.pop()
    return PackSize(amount, base) if amount > 0 else None


def their_size(name, size_text):
    """A competitor product's size: the size column as typed, else its name."""
    return pack_size(size_text) or pack_size(name)


def _word_list(text):
    """The words that name the product in their order, spelling-proof: no sizes, numbers, harakat or
    filler."""
    text = _DIACRITICS.sub('', (text or '').translate(_DIGITS).translate(_LETTERS).lower())
    out = []
    for word in _NOISE.sub(' ', text).split():
        if word.isdigit() or word in _STOP or len(word) < 2 or word in _LOOKUP or word[0].isdigit():
            continue
        # «الشمس» and «شمس» are one word here.
        out.append(word[2:] if word.startswith('ال') and len(word) > 4 else word)
    return out


def words(text):
    return frozenset(_word_list(text))


# A number printed on a pack as its price: not a variant of the product.
_PRINTED_PRICE = re.compile(rf'(?<![\w.])({_NUM})\s*ج(?![\w])')
_ANY_NUMBER = re.compile(_NUM)


def variant_numbers(text):
    """The numbers a name states besides its pack size and a printed price: the fat in «لبن 3%», the
    size in «بامبرز مقاس 4», the count in «44 قطعة». Two products whose names state different ones are
    two products."""
    text = (text or '').translate(_DIGITS)
    for pattern in (_COUNT_BEFORE, _COUNT_AFTER, _SIZE, _PRINTED_PRICE):
        text = pattern.sub(' ', text)
    return frozenset(f"{Decimal(n.replace('٫', '.')).normalize():f}" for n in _ANY_NUMBER.findall(text))


def other_variant(ours, theirs):
    """Whether two names state different numbers besides their pack size (`variant_numbers`)."""
    return variant_numbers(ours) != variant_numbers(theirs)


def same_pack(a, b):
    """One pack the same as the other: the same amount in the same base and as many packs together
    -- six 200 مل cans are not one 1.2 لتر bottle."""
    return bool(a and b) and (a.base, a.total, a.count) == (b.base, b.total, b.count)


def other_brand(ours, theirs):
    """Whether two names are two brands:
    a grocery name starts with its brand, «اطياب بيف برجر» and «اشهي بيف برجر». Two brands when
    neither name's first word is anywhere in the other: «أرز الضحى» and «الضحى أرز» are one."""
    mine, yours = _word_list(ours), _word_list(theirs)
    if not mine or not yours:
        return False
    return mine[0] not in yours and yours[0] not in mine


def similarity(a, b):
    return round(len(a & b) / len(a | b), 4) if a and b else 0.0


def suggest(ours, theirs):
    """Name suggestions: for each competitor product, up to SUGGESTIONS of our items of the same
    pack size sharing enough words, the closest first.

    `ours`: [(key, name)], our item and unit; `theirs`: [(key, name, size_text)]. Returns
    [(their key, our key, score, size label, common words)].
    """
    by_size = {}
    for key, name in ours:
        size = pack_size(name)
        if size:
            by_size.setdefault((size.base, size.total, size.count), []).append((key, words(name), name))
    found = []
    for key, name, size_text in theirs:
        size = their_size(name, size_text)
        if not size:
            continue
        mine = words(name)
        ranked = sorted(((similarity(mine, w), our_key, w, our_name)
                         for our_key, w, our_name in by_size.get((size.base, size.total, size.count), ())),
                        key=lambda t: (-t[0], t[1]))
        for score, our_key, w, our_name in ranked[:SUGGESTIONS]:
            if score >= MIN_SIMILARITY and not other_brand(our_name, name) and not other_variant(our_name, name):
                found.append((key, our_key, score, size.label(), ' '.join(sorted(mine & w))))
    return found
