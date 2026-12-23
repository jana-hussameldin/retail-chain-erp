"""One rebuild's memory of what it already looked up.

The day engine judges one day at a time, and for every day asked the database again for the same
errands, leaves, approved reviews, permissions, shift versions, holidays and branch policies --
some 15,000 queries for the nightly rebuild, a quarter of them for errands alone. None of those
change while the days are being judged, so each is read once per person (or per shift and date)
and answered from memory after that.

The memory lives in the context of one run of _cron_build_days and is shut when it ends: outside a
run every lookup goes to the database exactly as before, and the answers are the same either way.
"""

MEMO_KEY = 'retail_day_memo'
_CLOSED = '__closed__'


def day_memo(env):
    """The running rebuild's memory, or None outside one."""
    memo = env.context.get(MEMO_KEY)
    return None if memo is None or memo.get(_CLOSED) else memo


def close_memo(memo):
    memo.clear()
    memo[_CLOSED] = True
