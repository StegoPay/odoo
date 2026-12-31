"""The Store interface on top of Odoo's payment framework. The "order" the shared logic pays is a payment.transaction:
one per checkout attempt, for a sales order or an invoice. Transactions change only through Odoo's own processing
(`_process` -> `_validate_amount` -> `_apply_updates` -> `_set_done` / `_set_error`), so Odoo's post-processing confirms
the sales order, creates the payment and reconciles the invoice as for any other provider.

Collaborators are passed in already built (see PaymentProvider._stegopay_store), so this file has no Odoo imports and is
tested without Odoo.

License: LGPL-3
"""
import hashlib
import hmac
import json
import re
import time
import urllib.request
from contextlib import nullcontext

from .core import money
from .core.store import Store

CODE = 'stegopay'
RATES = 'https://api.frankfurter.dev/v1/latest'   # European Central Bank reference rates, daily
RATE_TTL = 3600
# What the customer reads on the payment status page when a payment was put aside (the detail goes to the chatter).
HOLD_MESSAGE = 'Your crypto payment needs a check by the shop. They will contact you.'

_rates = {}   # currency -> (rate, fetched at): per worker process


def apply_updates(tx, payment_data):
    """payment.transaction._apply_updates for this provider: what complete() and hold() asked for."""
    action = payment_data.get('stegopay_action')
    if action == 'done':
        tx.provider_reference = payment_data['stegopay_payment_id']
        tx._set_done()
    elif action == 'hold':
        tx._set_error(HOLD_MESSAGE)


def extract_amount_data(payment_data):
    """payment.transaction._extract_amount_data for this provider: Odoo checks the paid amount against the transaction
    once more when it is marked done (the shared logic already compared it with the payment's metadata)."""
    if payment_data.get('stegopay_action') != 'done':
        return None
    return {'amount': float(payment_data['amount']), 'currency_code': payment_data['currency']}


def http_get(url):
    req = urllib.request.Request(url, headers={'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.read().decode() if r.status == 200 else None
    except Exception:  # noqa: BLE001
        return None


class OdooStore(Store):
    def __init__(self, find_tx, cr, secret, post, logger, after_paid=None, http=None, clock=None, rates=None):
        """
        find_tx: fn(id) -> the provider's payment.transaction (sudo) or a falsy value
        cr: the database cursor (execute, fetchone, rowcount, savepoint)
        secret: the database secret; order keys are made with it
        post: fn(tx, text) -> None, an internal note on the transaction's sales orders / invoices
        after_paid: fn() -> None, asks Odoo to post-process the transaction soon (confirm the order, create the payment)
        """
        self.find_tx = find_tx
        self.cr = cr
        self.secret = secret
        self.post = post
        self.logger = logger
        self.after_paid = after_paid
        self.http = http or http_get
        self.clock = clock or time.time
        self.rates = _rates if rates is None else rates

    def order_key(self, tx_id):
        if not self.secret:
            raise RuntimeError('no database secret')
        return hmac.new(self.secret.encode(), ('order:%d' % tx_id).encode(), hashlib.sha256).hexdigest()[:32]

    def _must(self, tx_id):
        tx = self.find_tx(tx_id) if tx_id > 0 else None
        if not tx:
            raise RuntimeError('transaction %s not found' % tx_id)
        return tx

    def _savepoint(self):
        sp = getattr(self.cr, 'savepoint', None)
        return sp() if sp else nullcontext()

    # ------------------------------------------------------------------ Store

    def order(self, id):
        tx = self.find_tx(id) if id > 0 else None
        if not tx:
            return None
        cur = tx.currency_id
        return {
            'id': tx.id,
            'number': tx.reference,
            'key': self.order_key(tx.id),
            # the amount in the transaction's currency, as the customer saw it (Odoo keeps it as a float)
            'total': money.norm('%.*f' % (max(int(cur.decimal_places), 0), tx.amount)),
            'currency': cur.name,
            'needs_payment': tx.state in ('draft', 'pending'),
            'paid': tx.state == 'done',
            'status': tx.state,
        }

    def usd_rate(self, currency):
        if not re.match(r'^[A-Z]{3}$', currency or ''):
            return None
        now = int(self.clock())
        hit = self.rates.get(currency)
        if hit and now - hit[1] < RATE_TTL:
            return hit[0]
        body = self.http(RATES + '?base=' + currency + '&symbols=USD')
        try:
            usd = json.loads(body)['rates']['USD'] if isinstance(body, str) else None
        except (ValueError, KeyError, TypeError):
            usd = None
        if not isinstance(usd, (int, float)) or isinstance(usd, bool) or usd <= 0:
            self.log('error', 'exchange rate lookup failed for ' + currency)
            return None
        rate = ('%.8f' % usd).rstrip('0').rstrip('.')
        self.rates[currency] = (rate, now)
        return rate

    def last_payment(self, order_id):
        self.cr.execute('SELECT payment_id, amount_usd, amount, currency, created_at FROM stegopay_payment'
                        ' WHERE tx_id = %s ORDER BY id DESC LIMIT 1', (order_id,))
        row = self.cr.fetchone()
        if not row:
            return None
        return {'payment_id': row[0], 'amount_usd': row[1], 'amount': row[2], 'currency': row[3], 'created_at': int(row[4])}

    def save_payment(self, order_id, payment_id, amount_usd, amount, currency, now):
        self.cr.execute('INSERT INTO stegopay_payment (payment_id, tx_id, amount_usd, amount, currency, created_at)'
                        ' VALUES (%s, %s, %s, %s, %s, %s)', (payment_id, order_id, amount_usd, amount, currency, now))

    def claim(self, payment_id):
        # one row per payment id (unique): of two webhooks at once, only one inserts it; the other waits, then skips
        self.cr.execute('INSERT INTO stegopay_claim (payment_id, claimed_at) VALUES (%s, %s)'
                        ' ON CONFLICT (payment_id) DO NOTHING', (payment_id, int(self.clock())))
        return self.cr.rowcount == 1

    def unclaim(self, payment_id):
        self.cr.execute('DELETE FROM stegopay_claim WHERE payment_id = %s', (payment_id,))

    def complete(self, order_id, payment_id, note):
        tx = self._must(order_id)
        with self._savepoint():   # a failure here leaves the cursor usable for unclaim()
            o = self.order(order_id)
            tx._process(CODE, {'reference': tx.reference, 'stegopay_action': 'done', 'stegopay_payment_id': payment_id,
                               'amount': o['total'], 'currency': o['currency']})
            if tx.state != 'done':
                raise RuntimeError('transaction %s is %s, not done: %s' % (tx.reference, tx.state, tx.state_message or ''))
            self.post(tx, note)
        if self.after_paid:
            self.after_paid()

    def hold(self, order_id, note):
        tx = self._must(order_id)
        with self._savepoint():
            if tx.state in ('draft', 'pending', 'authorized'):
                tx._process(CODE, {'reference': tx.reference, 'stegopay_action': 'hold'})
            else:
                # done or cancelled: Odoo won't move it to error; the note and a log line say what to do
                self.log('warning', 'transaction needs a look: ' + note, {'tx': tx.reference})
            self.post(tx, note)

    def note(self, order_id, note):
        tx = self.find_tx(order_id) if order_id > 0 else None
        if tx:
            self.post(tx, note)

    def log(self, level, message, context=None):
        getattr(self.logger, 'warning' if level == 'warning' else level if level in ('error', 'info') else 'info')(
            'Cryptocurrency payments: %s%s', message, (' ' + json.dumps(context)) if context else '')
