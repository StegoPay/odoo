"""The module's logic, shared with the other StegoPay plugins and free of the platform (that lives behind the Store
interface), so it can be tested on its own. A faithful port of the PHP plugins' Logic class.

Flow: paying creates (or reuses) a hosted-checkout payment priced in US dollars and sends the customer there. Signed
webhooks come back to the module's webhook URL. A paid payment is read back through the API with our own key before
the order is marked paid, and each payment is recorded once.

License: LGPL-3
"""
import hashlib
import hmac
import json
import os
import re

from . import money

VERSION = '0.2.0'
AGENT = 'stegopay-odoo'
LOCAL_HTTP_ENV = 'STEGOPAY_ODOO_ALLOW_LOCAL_HTTP'
DEFAULT_API = 'https://api.stegopay.com'
MIN_USD = '0.50'
REUSE_SECONDS = 20 * 3600   # payment links last 24 h; start a new one well before that
SIG_MAX_AGE = 300
OPEN = ('open', 'pending', 'confirming', 'underpaid_pending')

UNAVAILABLE = 'Crypto payments are unavailable right now. Please try again in a few minutes.'


class CustomerError(Exception):
    """A refusal whose message can be shown to the customer as is."""


def _yes(v, default):
    return str(default if v is None else v).lower() in ('yes', 'on', '1', 'true')


def settings(o, test=None):
    """The settings for the active mode, from the module's options."""
    if test is None:
        test = _yes(o.get('test_mode'), 'no')
    pick = (lambda k: o.get('test_' + k)) if test else (lambda k: o.get('live_' + k))
    return {
        'test': test,
        'key': str(pick('api_key') or '').strip(),
        'secret': str(pick('webhook_secret') or '').strip(),
        'accept_late': _yes(o.get('accept_late'), 'yes'),
        'api': _api_base(str(o.get('api_base') or '').strip()),
    }


def _api_base(base):
    if re.match(r'^https://[a-z0-9.-]+(:\d+)?$', base, re.I):
        return base
    # Local tests only: plain http to this machine, when the server's environment allows it.
    if os.environ.get(LOCAL_HTTP_ENV) == '1' and re.match(r'^http://127\.0\.0\.1:\d+$', base):
        return base
    return DEFAULT_API


def to_usd(amount, currency, w):
    """Order total -> US dollars. Raises CustomerError."""
    if currency == 'USD':
        return money.norm(amount)
    rate = w.usd_rate(currency)
    if rate is None:
        w.log('error', 'no exchange rate to US dollars for ' + currency)
        raise CustomerError(UNAVAILABLE)
    return money.to_usd(money.norm(amount), rate)


def start_payment(order_id, urls, s, api, w, now):
    """The order's checkout link: a payment made for it in the last 20 hours with the same amount and still open, or a
    new one. Raises CustomerError.

    urls: {'success': thank-you page, 'cancel': the order's pay page}
    """
    from .client import ApiError
    if s['key'] == '' or s['secret'] == '':
        raise CustomerError('This payment method is not set up yet. Please choose another one.')
    o = w.order(order_id)
    if not o:
        raise CustomerError('Order not found.')
    if not o['needs_payment']:
        raise CustomerError('This order is not awaiting payment.')
    amount = money.norm(o['total'])
    usd = to_usd(amount, o['currency'], w)
    if money.cmp(usd, MIN_USD) < 0:
        raise CustomerError('This amount is too small to pay in crypto.')

    last = w.last_payment(order_id)
    if (last and last['amount'] == amount and last['currency'] == o['currency']
            and now - int(last['created_at']) < REUSE_SECONDS):
        try:
            p = api.get_payment(last['payment_id'])
            if p.get('status') in OPEN:
                return str(p['checkout_url'])
        except ApiError:
            pass   # fall through and start a new payment

    body = {
        'amount_usd': usd,
        'description': 'Order #' + str(o.get('number') or order_id),
        'metadata': {'order_id': order_id, 'order_key': str(o['key']), 'amount': amount, 'currency': o['currency']},
    }
    for k, field in (('success', 'success_url'), ('cancel', 'cancel_url')):
        if re.match(r'^https?://', str(urls.get(k) or ''), re.I):
            body[field] = str(urls[k])
    try:
        p = api.create_payment(body)
    except ApiError as e:
        w.log('error', 'could not create the payment: %s' % e, {'order': order_id})
        raise CustomerError(UNAVAILABLE)
    w.save_payment(order_id, str(p['payment_id']), usd, amount, o['currency'], now)
    w.note(order_id, 'Crypto payment %s started for %s USD (%s %s).' % (p['payment_id'], usd, amount, o['currency']))
    return str(p['checkout_url'])


# ------------------------------------------------------------------ webhooks

def verify(raw, ts, sig, secret, now):
    if secret == '' or ts is None or sig is None or not re.match(r'^\d{1,12}$', ts):
        return False
    if abs(now - int(ts)) > SIG_MAX_AGE:
        return False
    expected = hmac.new(secret.encode(), (ts + '.' + raw).encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig.strip().lower())


def webhook_mode(o, raw, ts, sig, now):
    """Settings of the mode (live or test) whose webhook secret signed this request, or None."""
    for test in (False, True):
        s = settings(o, test)
        if verify(raw, ts, sig, s['secret'], now):
            return s
    return None


def webhook(raw, ts, sig, s, api, w, now):
    """Returns (http status, short text)."""
    from .client import ApiError
    if not verify(raw, ts, sig, s['secret'], now):
        return 401, 'bad signature'
    try:
        ev = json.loads(raw)
    except ValueError:
        ev = None
    if not isinstance(ev, dict) or not isinstance(ev.get('type'), str) or not isinstance(ev.get('data'), dict):
        return 400, 'bad body'
    type_ = ev['type']
    if not type_.startswith('payment.'):
        return 200, 'ignored'
    pid = str(ev['data'].get('payment_id') or '')

    # Don't trust the webhook's copy: read the payment back with our own key.
    try:
        p = api.get_payment(pid)
    except ApiError:
        return 503, 'could not confirm the payment'   # retried later
    meta = p.get('metadata') if isinstance(p.get('metadata'), dict) else {}
    try:
        order_id = int(meta.get('order_id') or 0)
    except (TypeError, ValueError):
        order_id = 0
    o = w.order(order_id) if order_id > 0 else None
    if (not o or not isinstance(meta.get('order_key'), str) or not hmac.compare_digest(str(o['key']), meta['order_key'])
            or not isinstance(meta.get('amount'), str) or not isinstance(meta.get('currency'), str)):
        w.log('warning', "webhook for a payment that is not one of this store's orders", _summary(p))
        return 200, 'ignored'
    status = str(p.get('status') or '')
    what = _describe(p)

    if status not in ('paid', 'paid_late'):
        if type_ == 'payment.underpaid' and status == 'underpaid':
            w.hold(order_id, 'Crypto payment %s ended short: %s. Contact the customer for the rest, or refund what arrived.' % (pid, what))
        elif type_ == 'payment.confirming':
            w.note(order_id, 'Crypto payment %s seen, waiting for network confirmations: %s.' % (pid, what))
        elif type_ == 'payment.expired':
            w.note(order_id, 'Crypto payment %s expired with nothing paid.' % pid)
        return 200, 'noted'
    if not w.claim(pid):
        return 200, 'already recorded'
    try:
        amount = money.norm(meta['amount'])
        if o.get('paid') and not o['needs_payment']:
            # Paid twice (two checkouts, or an older checkout paid after the order was paid another way). The order
            # keeps its status, whatever this payment's amount: holding a paid order would stop it being fulfilled.
            w.note(order_id, 'Crypto payment %s received for an order that was already %s: %s. It was paid twice: refund this one from your wallet.' % (pid, o['status'], what))
            w.log('warning', 'order %s paid twice' % order_id, _summary(p))
        elif status == 'paid_late' and not s['accept_late']:
            w.hold(order_id, 'Crypto payment %s arrived in full after its price ran out: %s. Not applied automatically (setting). Check it and complete the order by hand.' % (pid, what))
        elif o['currency'] != meta['currency'] or money.cmp(money.norm(o['total']), amount) != 0:
            w.hold(order_id, 'Crypto payment %s paid %s %s, but the order is now %s %s. Check the difference.' % (pid, amount, meta['currency'], o['total'], o['currency']))
        elif o['needs_payment']:
            w.complete(order_id, pid, 'Crypto payment %s received: %s.' % (pid, what) + (' It arrived after its price ran out.' if status == 'paid_late' else ''))
        else:
            # The order was cancelled or failed: there is no account credit, so the merchant decides.
            w.hold(order_id, 'Crypto payment %s received for an order that was already %s: %s. Refund it, or keep it and fulfil the order.' % (pid, o['status'], what))
    except Exception as e:
        w.unclaim(pid)
        w.log('error', 'could not record the payment: %s' % e, {'order': order_id})
        return 500, 'could not record'
    return 200, 'ok'


def _describe(p):
    bits = []
    if p.get('amount_usd') is not None:
        bits.append('%s USD' % p['amount_usd'])
    if isinstance(p.get('asset'), (str, int, float)) and not isinstance(p.get('asset'), bool):
        bits.append('paid in %s' % p['asset'])
    return ', '.join(bits) if bits else 'no details'


def _summary(d):
    return {k: str(d[k]) for k in ('payment_id', 'status', 'amount_usd', 'asset', 'amount', 'received', 'overpaid')
            if isinstance(d.get(k), (str, int, float)) and not isinstance(d.get(k), bool)}
