"""The shared logic (payment_stegopay/core) against a fake Store and a fake API: the same cases as the other StegoPay
plugins (a port of their tests/core.php)."""
import hashlib
import hmac
import json
import os
import re
from urllib.parse import urlparse

from harness import eq, raises_msg, t

from payment_stegopay.core import logic, money
from payment_stegopay.core.client import Client
from payment_stegopay.core.logic import CustomerError
from payment_stegopay.core.store import Store


class FakeStore(Store):
    def __init__(self):
        self.orders = {}
        self.rates = {'EUR': '1.0597', 'GBP': '1.2711'}
        self.payments = {}   # order id => last payment
        self.claimed = {}
        self.completed = []  # (order, pid)
        self.held = []       # (order, note)
        self.notes = []      # (order, note)
        self.logs = []
        self.fail_complete = False

    def order(self, id): return self.orders.get(id)
    def usd_rate(self, c): return self.rates.get(c)
    def last_payment(self, id): return self.payments.get(id)

    def save_payment(self, id, pid, usd, amt, cur, now):
        self.payments[id] = {'payment_id': pid, 'amount_usd': usd, 'amount': amt, 'currency': cur, 'created_at': now}

    def claim(self, pid):
        if pid in self.claimed:
            return False
        self.claimed[pid] = True
        return True

    def unclaim(self, pid): self.claimed.pop(pid, None)

    def complete(self, id, pid, note):
        if self.fail_complete:
            raise RuntimeError('db down')
        self.completed.append((id, pid))
        self.orders[id].update(needs_payment=False, paid=True, status='Payment accepted')

    def hold(self, id, note):
        self.held.append((id, note))
        self.orders[id]['status'] = 'Crypto payment: check needed'

    def note(self, id, note): self.notes.append((id, note))
    def log(self, level, m, c=None): self.logs.append((level, m))


class FakeApi:
    def __init__(self):
        self.calls = []
        self.payments = {}   # pid => payment as the API returns it
        self.down = False
        self.next = 1

    def transport(self):
        def fn(method, url, headers, body):
            self.calls.append((method, urlparse(url).path, None if body is None else json.loads(body)))
            if self.down:
                return 502, '{"detail":"down"}'
            if method == 'POST':
                b = json.loads(body)
                pid = 'pay_test%d' % self.next
                self.next += 1
                self.payments[pid] = {'payment_id': pid, 'status': 'open', 'amount_usd': b['amount_usd'], 'metadata': b['metadata'],
                                      'checkout_url': 'https://stegopay.com/checkout/' + pid, 'asset': None}
                return 201, json.dumps(self.payments[pid])
            pid = urlparse(url).path.rsplit('/', 1)[-1]
            return (200, json.dumps(self.payments[pid])) if pid in self.payments else (404, '{"detail":"no such payment"}')
        return fn

    def creates(self): return sum(1 for c in self.calls if c[0] == 'POST')


NOW = 1798700000
SECRET = 'whsec_live'
OPTS = {'live_api_key': 'stego_live_x', 'live_webhook_secret': SECRET, 'test_api_key': 'stego_test_x', 'test_webhook_secret': 'whsec_test', 'test_mode': 'no', 'accept_late': 'yes'}
URLS = {'success': 'https://shop.example/payment/status', 'cancel': 'https://shop.example/shop/payment'}


def world(**order):
    w = FakeStore()
    w.orders[7] = {'id': 7, 'key': 'ORDKEYABC', 'total': '49.00', 'currency': 'USD', 'needs_payment': True, 'paid': False, 'status': 'Awaiting crypto payment'}
    w.orders[7].update(order)
    api = FakeApi()
    return w, api, Client('https://api.stegopay.com', 'stego_live_x', api.transport())


def signed(ev, secret=SECRET, ts=NOW):
    raw = json.dumps(ev)
    return raw, str(ts), hmac.new(secret.encode(), (str(ts) + '.' + raw).encode(), hashlib.sha256).hexdigest()


def hook(api, c, w, type_, pid, s, secret=SECRET):
    raw, ts, sig = signed({'event_id': 'evt_1', 'type': type_, 'created_at': '2026-12-31T00:00:00Z', 'data': {'payment_id': pid, 'status': 'paid'}}, secret)
    return logic.webhook(raw, ts, sig, s, c, w, NOW)


def paid_flow(status='paid', **order):
    w, api, c = world(**order)
    s = logic.settings(OPTS)
    logic.start_payment(7, URLS, s, c, w, NOW)
    pid = w.payments[7]['payment_id']
    api.payments[pid]['status'] = status
    api.payments[pid]['asset'] = 'USDT-TRON'
    return w, api, c, s, pid


def start(w, c, s=None, now=NOW):
    return lambda: logic.start_payment(7, URLS, s or logic.settings(OPTS), c, w, now)


# ------------------------------------------------------------------ starting a payment
@t('USD order: one payment for the exact total, tied to the order and its key, with return links')
def _():
    w, api, c = world()
    url = logic.start_payment(7, URLS, logic.settings(OPTS), c, w, NOW)
    eq(url, 'https://stegopay.com/checkout/pay_test1')
    body = api.calls[0][2]
    eq(body['amount_usd'], '49.00')
    eq(body['metadata'], {'order_id': 7, 'order_key': 'ORDKEYABC', 'amount': '49.00', 'currency': 'USD'})
    eq([body['success_url'], body['cancel_url']], [URLS['success'], URLS['cancel']])
    eq(body['description'], 'Order #7')
    eq(w.payments[7]['payment_id'], 'pay_test1')


@t('EUR order: converted with the rate, rounded half-up')
def _():
    w, api, c = world(total='46.00', currency='EUR')
    logic.start_payment(7, URLS, logic.settings(OPTS), c, w, NOW)
    eq(api.calls[0][2]['amount_usd'], '48.75')   # 46 x 1.0597 = 48.7462
    eq(api.calls[0][2]['metadata']['amount'], '46.00')


@t('no exchange rate: refused, nothing created')
def _():
    w, api, c = world(currency='JPY', total='7000')
    raises_msg(start(w, c), r'unavailable right now', CustomerError)
    eq(api.creates(), 0)


@t('under $0.50: refused')
def _():
    w, api, c = world(total='0.49')
    raises_msg(start(w, c), r'too small', CustomerError)


@t('not set up (no key for the mode): refused')
def _():
    w, api, c = world()
    s = logic.settings({**OPTS, 'test_mode': 'yes', 'test_api_key': ''})
    eq([s['test'], s['key']], [True, ''])
    raises_msg(start(w, c, s), r'not set up', CustomerError)
    eq(api.creates(), 0)


@t('order already paid: refused')
def _():
    w, api, c = world(needs_payment=False, status='processing')
    raises_msg(start(w, c), r'not awaiting payment', CustomerError)


@t('placing the order again: the open payment is reused, not a second one')
def _():
    w, api, c = world()
    s = logic.settings(OPTS)
    a = logic.start_payment(7, URLS, s, c, w, NOW)
    b = logic.start_payment(7, URLS, s, c, w, NOW + 600)
    eq([a, api.creates()], [b, 1])


@t('a new payment when the old one expired, is too old, the total changed, or the API failed')
def _():
    w, api, c = world()
    s = logic.settings(OPTS)
    logic.start_payment(7, URLS, s, c, w, NOW)
    api.payments['pay_test1']['status'] = 'expired'
    logic.start_payment(7, URLS, s, c, w, NOW + 60)
    eq(api.creates(), 2, 'expired')
    logic.start_payment(7, URLS, s, c, w, NOW + 60 + logic.REUSE_SECONDS)
    eq(api.creates(), 3, 'too old')
    w.orders[7]['total'] = '50.00'
    logic.start_payment(7, URLS, s, c, w, NOW + 70 + logic.REUSE_SECONDS)
    eq(api.creates(), 4, 'total changed')
    del api.payments[w.payments[7]['payment_id']]   # 404 on read
    logic.start_payment(7, URLS, s, c, w, NOW + 80 + logic.REUSE_SECONDS)
    eq(api.creates(), 5, 'unreadable')


@t('API down while creating: a customer-safe message and a log line')
def _():
    w, api, c = world()
    api.down = True
    raises_msg(start(w, c), r'unavailable right now', CustomerError)
    eq(w.logs[0][0], 'error')
    eq(w.payments, {})


# ------------------------------------------------------------------ webhooks
@t('paid: read back from the API, then the order completes once with the payment id')
def _():
    w, api, c, s, pid = paid_flow()
    eq(hook(api, c, w, 'payment.paid', pid, s), (200, 'ok'))
    eq(w.completed, [(7, pid)])
    eq(hook(api, c, w, 'payment.paid', pid, s), (200, 'already recorded'))
    eq(len(w.completed), 1)


@t('a forged "paid" the API does not back: nothing completes')
def _():
    w, api, c, s, pid = paid_flow('pending')
    eq(hook(api, c, w, 'payment.paid', pid, s)[0], 200)
    eq(w.completed, [])


@t('bad signature, other secret, or a stale timestamp: 401 and nothing read')
def _():
    w, api, c, s, pid = paid_flow()
    n = len(api.calls)
    eq(hook(api, c, w, 'payment.paid', pid, s, 'whsec_wrong')[0], 401)
    raw, ts, sig = signed({'type': 'payment.paid', 'data': {'payment_id': pid}}, SECRET, NOW - 301)
    eq(logic.webhook(raw, ts, sig, s, c, w, NOW)[0], 401)
    eq(logic.webhook('{"type":"payment.paid","data":{}}', str(NOW), '', s, c, w, NOW)[0], 401)
    eq(len(api.calls), n)
    eq(w.completed, [])


@t("another store's payment (order key differs): ignored")
def _():
    w, api, c, s, pid = paid_flow()
    api.payments[pid]['metadata']['order_key'] = 'ORDKEYOTHER'
    eq(hook(api, c, w, 'payment.paid', pid, s), (200, 'ignored'))
    eq(w.completed, [])


@t('paid late: completes when allowed, held for review when not')
def _():
    w, api, c, s, pid = paid_flow('paid_late')
    eq(hook(api, c, w, 'payment.paid_late', pid, s), (200, 'ok'))
    eq(w.completed, [(7, pid)])
    w, api, c, s, pid = paid_flow('paid_late')
    s = logic.settings({**OPTS, 'accept_late': 'no'})
    hook(api, c, w, 'payment.paid_late', pid, s)
    eq([w.completed, len(w.held)], [[], 1])


@t('order total changed since the payment started: held, not completed')
def _():
    w, api, c, s, pid = paid_flow()
    w.orders[7]['total'] = '59.00'
    hook(api, c, w, 'payment.paid', pid, s)
    eq([w.completed, len(w.held)], [[], 1])
    eq(bool(re.search(r'order is now 59.00 USD', w.held[0][1])), True)


@t('paid twice: an order already paid keeps its status, gets a note')
def _():
    w, api, c, s, pid = paid_flow()
    w.orders[7].update(needs_payment=False, paid=True, status='Shipped')
    hook(api, c, w, 'payment.paid', pid, s)
    eq([w.completed, w.held, w.orders[7]['status']], [[], [], 'Shipped'])
    eq(bool(re.search(r'paid twice', w.notes[-1][1])), True)


@t('an older checkout for a different total paid after the order was paid: note only, the paid order is never held')
def _():
    w, api, c, s, pid = paid_flow()
    w.orders[7].update(total='92.00', needs_payment=False, paid=True, status='Shipped')   # a second checkout was paid first
    eq(hook(api, c, w, 'payment.paid', pid, s), (200, 'ok'))
    eq([w.completed, w.held, w.orders[7]['status']], [[], [], 'Shipped'])
    eq(bool(re.search(r'paid twice', w.notes[-1][1])), True)
    w, api, c, s, pid = paid_flow('paid_late')
    w.orders[7].update(needs_payment=False, paid=True, status='Shipped')
    hook(api, c, w, 'payment.paid_late', pid, logic.settings({**OPTS, 'accept_late': 'no'}))
    eq([w.completed, w.held, w.orders[7]['status']], [[], [], 'Shipped'], 'late, setting off, order already paid')


@t('paid after the order was cancelled: held for the merchant')
def _():
    w, api, c, s, pid = paid_flow()
    w.orders[7].update(needs_payment=False, status='Canceled')
    hook(api, c, w, 'payment.paid', pid, s)
    eq([w.completed, len(w.held)], [[], 1])


@t('short payment ended: held; seen and expired: notes only')
def _():
    w, api, c, s, pid = paid_flow('underpaid')
    hook(api, c, w, 'payment.underpaid', pid, s)
    eq(len(w.held), 1)
    w, api, c, s, pid = paid_flow('confirming')
    before = len(w.notes)
    hook(api, c, w, 'payment.confirming', pid, s)
    api.payments[pid]['status'] = 'expired'
    hook(api, c, w, 'payment.expired', pid, s)
    eq([len(w.notes) - before, w.held, w.completed], [2, [], []])


@t('API down while confirming a paid webhook: 503 so it is retried, and nothing claimed')
def _():
    w, api, c, s, pid = paid_flow()
    api.down = True
    eq(hook(api, c, w, 'payment.paid', pid, s)[0], 503)
    api.down = False
    eq(hook(api, c, w, 'payment.paid', pid, s), (200, 'ok'))


@t('recording fails: 500, unclaimed, and the retry completes it')
def _():
    w, api, c, s, pid = paid_flow()
    w.fail_complete = True
    eq(hook(api, c, w, 'payment.paid', pid, s)[0], 500)
    w.fail_complete = False
    eq(hook(api, c, w, 'payment.paid', pid, s), (200, 'ok'))
    eq(len(w.completed), 1)


@t('non-payment events are ignored without an API call')
def _():
    w, api, c, s, pid = paid_flow()
    n = len(api.calls)
    raw, ts, sig = signed({'type': 'deposit.confirmed', 'data': {'x': 1}})
    eq(logic.webhook(raw, ts, sig, s, c, w, NOW), (200, 'ignored'))
    eq(len(api.calls), n)


@t('the test secret picks test mode')
def _():
    raw, ts, sig = signed({'type': 'payment.paid', 'data': {}}, 'whsec_test')
    s = logic.webhook_mode(OPTS, raw, ts, sig, NOW)
    eq([s['test'], s['key']], [True, 'stego_test_x'])
    eq(logic.webhook_mode(OPTS, raw, ts, 'bad', NOW), None)


# ------------------------------------------------------------------ settings and money
@t('API base: https only; plain http to 127.0.0.1 only with the env switch')
def _():
    eq(logic.settings({**OPTS, 'api_base': 'http://evil.example'})['api'], logic.DEFAULT_API)
    eq(logic.settings({**OPTS, 'api_base': 'http://127.0.0.1:8472'})['api'], logic.DEFAULT_API)
    os.environ['STEGOPAY_ODOO_ALLOW_LOCAL_HTTP'] = '1'
    try:
        eq(logic.settings({**OPTS, 'api_base': 'http://127.0.0.1:8472'})['api'], 'http://127.0.0.1:8472')
    finally:
        del os.environ['STEGOPAY_ODOO_ALLOW_LOCAL_HTTP']
    eq(logic.settings({**OPTS, 'api_base': 'https://api.example.com'})['api'], 'https://api.example.com')


@t('money: rounding and refusals')
def _():
    eq(money.to_usd('10.00', '1.0597'), '10.60')
    eq(money.to_usd('0.01', '0.5'), '0.01')   # 0.005 rounds up
    eq(money.norm('7'), '7.00')
    for bad in ['-1', '1e3', 'abc', '']:
        try:
            money.norm(bad)
        except ValueError:
            continue
        raise AssertionError('accepted ' + bad)
    try:
        money.to_usd('1.00', '0')
    except ValueError:
        pass
    else:
        raise AssertionError('zero rate accepted')
