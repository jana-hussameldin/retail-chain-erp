"""WhatsApp links, the way HR reaches applicants and staff (wa.me, nothing sent by the server)."""
import re
from urllib.parse import quote


def egyptian_whatsapp(number):
    """'01xxxxxxxxx', '+20 1xx...', '0020...' as wa.me wants it (20 and the national digits);
    False for anything that is not an Egyptian mobile."""
    digits = re.sub(r'\D', '', number or '')
    if digits.startswith('0020'):
        digits = digits[2:]
    if digits.startswith('01') and len(digits) == 11:
        digits = '2' + digits
    return digits if re.fullmatch(r'201\d{9}', digits) else False


def whatsapp_link(number, text):
    """The wa.me address that opens a chat with `number` and `text` typed in, or False."""
    number = egyptian_whatsapp(number)
    return number and 'https://wa.me/%s?text=%s' % (number, quote(text))
