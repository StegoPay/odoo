"""OdooStore against stand-ins for Odoo's payment.transaction (its _process / _validate_amount / _set_* state machine,
calling this module's apply_updates and extract_amount_data) and the database cursor (in-memory SQLite with the
module's two tables as models/stegopay_records.py declares them)."""
import contextlib
import json
import os
import re
import sqlite3

from harness import eq, t

from core_tests import NOW, OPTS, FakeApi, hook
from payment_stegopay import odoo_store
from payment_stegopay.core import logic
from payment_stegopay.core.client import Client
from payment_stegopay.odoo_store import OdooStore

HERE = os.path.dirname(os.path.abspath(__file__))
SECRET = 'odoo-database-secret-0123456789'


class Cursor:
    """psycopg2-style (%s) cursor over SQLite, with Odoo's savepoint(). Like PostgreSQL, a failed statement aborts the
    transaction: every later statement fails until a rollback to a savepoint."""
    def __init__(self):
        self.db = sqlite3.connect(':memory:', isolation_level=None)
        self.db.execute('BEGIN')
        # the tables Odoo creates from models/stegopay_records.py (plus its id column)
        self.db.execute('CREATE TABLE stegopay_payment (id INTEGER PRIMARY KEY AUTOINCREMENT, payment_id TEXT NOT NULL UNIQUE,'
                        ' tx_id INTEGER NOT NULL, amount_usd TEXT NOT NULL, amount TEXT NOT NULL, currency TEXT NOT NULL,'
                        ' created_at INTEGER NOT NULL)')
        self.db.execute('CREATE TABLE stegopay_claim (id INTEGER PRIMARY KEY AUTOINCREMENT, payment_id TEXT NOT NULL UNIQUE,'
                        ' claimed_at INTEGER NOT NULL)')
        self.cur = self.db.cursor()
        self.rowcount = -1
        self.n = 0
        self.aborted = False

    def execute(self, sql, params=()):
        if self.aborted:
            raise RuntimeError('current transaction is aborted, commands ignored until end of transaction block')
        try:
            self.cur.execute(sql.replace('%s', '?'), params)
        except sqlite3.Error:
            self.aborted = True
            raise
        self.rowcount = self.cur.rowcount

    def fetchone(self):
        return self.cur.fetchone()

    @contextlib.contextmanager
    def savepoint(self):
        self.n += 1
        name = 'sp%d' % self.n
        self.db.execute('SAVEPOINT ' + name)
        try:
            yield
        except Exception:
            self.db.execute('ROLLBACK TO SAVEPOINT ' + name)
            self.aborted = False
            raise
        self.db.execute('RELEASE SAVEPOINT ' + name)

    def count(self, table):
        return self.db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]


class Currency:
    def __init__(self, name, decimal_places=2):
        self.name, self.decimal_places = name, decimal_places


class Tx:
    """payment.transaction as far as this provider goes: Odoo's processing and state rules, our hooks."""
    def __init__(self, **v):
        self.id = v.get('id', 7)
        self.reference = v.get('reference', 'S00042-1')
        self.amount = v.get('amount', 52.0)
        self.currency_id = v.get('currency_id', Currency('EUR'))
        self.state = v.get('state', 'draft')
        self.state_message = None
        self.provider_reference = None
        self.provider_id = v.get('provider_id', 1)
        self.fail_done = False
        self.cr = None   # set by World: the ORM writes through the same cursor

    # Odoo's payment.transaction._process
    def _process(self, provider_code, payment_data):
        assert provider_code == 'stegopay'
        previous = self.state
        self._validate_amount(payment_data)
        if self.state == 'error' and self.state != previous:
            return self
        odoo_store.apply_updates(self, payment_data)
        return self

    def _validate_amount(self, payment_data):
        data = odoo_store.extract_amount_data(payment_data)
        if data is None:
            return
        if round(data['amount'] - self.amount, self.currency_id.decimal_places) != 0:
            self._set_error("The amount from the payment data doesn't match the one from the transaction.")
        elif data['currency_code'] != self.currency_id.name:
            self._set_error("The currency from the payment data doesn't match the one from the transaction.")

    def _update(self, allowed, target, msg):
        if self.state in allowed:
            self.state, self.state_message = target, msg

    def _set_done(self, state_message=None):
        if self.fail_done:
            self.cr.execute('UPDATE payment_transaction SET state = %s', ('done',))   # no such table: the write fails
        self._update(('draft', 'pending', 'authorized', 'error'), 'done', state_message)

    def _set_error(self, state_message):
        self._update(('draft', 'pending', 'authorized'), 'error', state_message)


class Log:
    def __init__(self):
        self.lines = []
    def error(self, fmt, *a): self.lines.append(('error', fmt % a))
    def warning(self, fmt, *a): self.lines.append(('warning', fmt % a))
    def info(self, fmt, *a): self.lines.append(('info', fmt % a))


class Net:
    def __init__(self):
        self.calls, self.last = 0, None
        self.body = '{"amount":1.0,"base":"EUR","date":"2026-12-30","rates":{"USD":1.0597}}'
    def __call__(self, url):
        self.calls += 1
        self.last = url
        return self.body


class World:
    def __init__(self, **tx):
        self.txs = {7: Tx(**tx)}
        self.cr = Cursor()
        self.notes = []   # (tx id, text)
        self.paid_triggers = 0
        self.log = Log()
        self.net = Net()
        self.now = NOW
        self.rates = {}
        self.st = self.store(SECRET)
        for tx in self.txs.values():
            tx.cr = self.cr

    def store(self, secret):
        def after_paid():
            self.paid_triggers += 1
        return OdooStore(lambda i: self.txs.get(i), self.cr, secret, lambda tx, text: self.notes.append((tx.id, text)),
                         self.log, after_paid, self.net, lambda: self.now, self.rates)


# ------------------------------------------------------------------ adapter tests

@t('odoo order(): a draft transaction awaits payment; amount from the float, as the customer saw it; key ties it to this database')
def _():
    w = World()
    o = w.st.order(7)
    eq([o['id'], o['number'], o['total'], o['currency'], o['needs_payment'], o['paid'], o['status']],
       [7, 'S00042-1', '52.00', 'EUR', True, False, 'draft'])
    import hashlib
    import hmac
    eq(o['key'], hmac.new(SECRET.encode(), b'order:7', hashlib.sha256).hexdigest()[:32])
    eq(w.store('another-db').order(7)['key'] == o['key'], False, 'another database, another key')
    eq([w.st.order(8), w.st.order(0)], [None, None])
    w.txs[7].amount, w.txs[7].currency_id = 0.1 + 0.2, Currency('USD')
    eq(w.st.order(7)['total'], '0.30', 'float noise')
    w.txs[7].amount, w.txs[7].currency_id = 7000.0, Currency('JPY', 0)
    eq(w.st.order(7)['total'], '7000.00')


@t('odoo order(): draft and pending take a payment; done counts as paid; error, cancel and authorized do neither')
def _():
    for state, needs, paid in [('draft', True, False), ('pending', True, False), ('done', False, True),
                               ('error', False, False), ('cancel', False, False), ('authorized', False, False)]:
        eq([World(state=state).st.order(7)[k] for k in ('needs_payment', 'paid')], [needs, paid], state)


@t('odoo usd_rate(): the ECB rate, cached for an hour; failures logged; only ISO codes')
def _():
    w = World()
    eq(w.st.usd_rate('EUR'), '1.0597')
    eq(w.net.last, 'https://api.frankfurter.dev/v1/latest?base=EUR&symbols=USD')
    eq([w.st.usd_rate('EUR'), w.net.calls], ['1.0597', 1], 'cached')
    w.now += 3601
    w.st.usd_rate('EUR')
    eq(w.net.calls, 2, 'expired')
    w.net.body = 'oops'
    eq(w.st.usd_rate('GBP'), None)
    eq(w.log.lines[0][0], 'error')
    eq([w.st.usd_rate('eur'), w.st.usd_rate('US D')], [None, None])


@t('odoo save_payment()/last_payment(): the newest payment of the transaction, from the module\'s table')
def _():
    w = World()
    eq(w.st.last_payment(7), None)
    w.st.save_payment(7, 'pay_a', '55.10', '52.00', 'EUR', NOW)
    w.st.save_payment(7, 'pay_b', '56.00', '53.00', 'EUR', NOW + 5)
    w.st.save_payment(9, 'pay_c', '1.00', '1.00', 'USD', NOW + 9)
    eq(w.st.last_payment(7), {'payment_id': 'pay_b', 'amount_usd': '56.00', 'amount': '53.00', 'currency': 'EUR', 'created_at': NOW + 5})


@t('odoo claim(): only the first caller wins; unclaim() lets a retry win again')
def _():
    w = World()
    eq([w.st.claim('pay_a'), w.st.claim('pay_a'), w.st.claim('pay_b')], [True, False, True])
    w.st.unclaim('pay_a')
    eq([w.st.claim('pay_a'), w.cr.count('stegopay_claim')], [True, 2])


@t('odoo complete(): through Odoo\'s _process: done, provider reference = payment id, a note, post-processing asked for')
def _():
    w = World(state='pending')
    w.st.complete(7, 'pay_x', 'Crypto payment pay_x received.')
    tx = w.txs[7]
    eq([tx.state, tx.provider_reference, w.notes, w.paid_triggers], ['done', 'pay_x', [(7, 'Crypto payment pay_x received.')], 1])


@t('odoo complete(): Odoo\'s own amount check refusing it (amount changed under us) raises, so the webhook unclaims')
def _():
    w = World()
    o = w.st.order(7)
    w.st.order = lambda i: dict(o, total='51.00')   # what the shared logic saw is not what Odoo has
    try:
        w.st.complete(7, 'pay_x', 'paid')
        raise AssertionError('no raise')
    except RuntimeError as e:
        eq(bool(re.search(r'is error, not done', str(e))), True)
    eq([w.notes, w.paid_triggers], [[], 0])


@t('odoo complete(): a failure inside rolls back to the savepoint; the cursor still works for unclaim()')
def _():
    w = World()
    w.st.claim('pay_x')
    w.txs[7].fail_done = True
    try:
        w.st.complete(7, 'pay_x', 'paid')
        raise AssertionError('no raise')
    except sqlite3.Error:
        pass
    w.st.unclaim('pay_x')
    eq([w.cr.count('stegopay_claim'), w.txs[7].state, w.notes], [0, 'draft', []])


@t('odoo hold(): an open transaction goes to error with a customer-safe message; the detail goes to the chatter')
def _():
    w = World(state='pending')
    w.st.hold(7, 'Crypto payment pay_x ended short: 20 USD.')
    tx = w.txs[7]
    eq([tx.state, tx.state_message, w.notes], ['error', odoo_store.HOLD_MESSAGE, [(7, 'Crypto payment pay_x ended short: 20 USD.')]])
    eq('StegoPay' in odoo_store.HOLD_MESSAGE, False)


@t('odoo hold(): a done or cancelled transaction keeps its state; note plus a log line')
def _():
    for state in ('done', 'cancel'):
        w = World(state=state)
        w.st.hold(7, 'check me')
        eq([w.txs[7].state, w.notes, w.log.lines[0][0]], [state, [(7, 'check me')], 'warning'], state)


@t('odoo note(): an internal note; a missing transaction is skipped')
def _():
    w = World()
    w.st.note(7, 'seen')
    w.st.note(99, 'nobody')
    eq(w.notes, [(7, 'seen')])


@t('odoo end to end through the logic: EUR priced in USD with the reference, paid once, repeats change nothing')
def _():
    w = World()
    api = FakeApi()
    c = Client('https://api.stegopay.com', 'stego_live_x', api.transport())
    s = logic.settings(OPTS)
    logic.start_payment(7, {'success': 'https://shop.example/payment/status'}, s, c, w.st, NOW)
    body = api.calls[0][2]
    eq([body['amount_usd'], body['description'], body['metadata']['amount'], body['metadata']['currency']],
       ['55.10', 'Order #S00042-1', '52.00', 'EUR'])
    pid = w.st.last_payment(7)['payment_id']
    api.payments[pid]['status'] = 'paid'
    eq(hook(api, c, w.st, 'payment.paid', pid, s), (200, 'ok'))
    eq(hook(api, c, w.st, 'payment.paid', pid, s), (200, 'already recorded'))
    eq([w.txs[7].state, w.txs[7].provider_reference, w.paid_triggers], ['done', pid, 1])
    # a second payment for the same transaction: a note, no second completion
    api.payments['pay_extra'] = dict(api.payments[pid], payment_id='pay_extra')
    hook(api, c, w.st, 'payment.paid', 'pay_extra', s)
    eq([w.paid_triggers, bool(re.search(r'paid twice', w.notes[-1][1]))], [1, True])


@t('odoo: the test tables match the fields models/stegopay_records.py declares')
def _():
    src = open(os.path.join(HERE, '..', 'payment_stegopay', 'models', 'stegopay_records.py')).read()
    declared = set(re.findall(r'^\s+(\w+) = fields\.', src, re.M))
    eq(declared, {'payment_id', 'tx_id', 'amount_usd', 'amount', 'currency', 'created_at', 'claimed_at'})
    eq(len(re.findall(r"models\.Constraint\(\s*'UNIQUE\(payment_id\)'", src)), 2)


@t('powered-by: a provider setting, on by default, and a line under "Cryptocurrency" on the payment form only when on')
def _():
    import xml.etree.ElementTree as ET
    base = os.path.join(HERE, '..', 'payment_stegopay')
    model = open(os.path.join(base, 'models', 'payment_provider.py')).read()
    eq(bool(re.search(r'stegopay_powered_by = fields\.Boolean\(\s*string="Powered by", default=True', model)), True, 'field, default on')
    form = ET.parse(os.path.join(base, 'views', 'payment_provider_views.xml')).getroot()
    eq(len(form.findall(".//field[@name='stegopay_powered_by']")), 1, 'in the provider form')
    tpl = ET.parse(os.path.join(base, 'views', 'payment_stegopay_templates.xml')).getroot()
    method = [x for x in tpl.findall('template') if x.get('id') == 'payment_method_form'][0]
    xp = method.find("xpath[@expr=\"//div[@t-if='not is_html_empty(provider_sudo.pre_msg)']\"]")
    eq(xp.get('position'), 'before')
    line = xp.find('div')
    eq(line.get('t-if'), "provider_sudo.code == 'stegopay' and provider_sudo.stegopay_powered_by")
    eq(''.join(line.itertext()).split(), ['Powered', 'by', 'StegoPay'])
    a = line.find('a')
    eq([a.get('href'), a.get('target'), a.get('rel')], ['https://stegopay.com', '_blank', 'noopener'])
    hide = method.find("xpath[@expr=\"//t[@t-set='hide_secured_by']\"]/attribute")
    eq(hide.get('add'), "or provider_sudo.code == 'stegopay'", 'Odoo\'s own "Secured by" line stays hidden')
