"""Everything the logic needs from the platform, behind one interface so it can be tested without it.

License: LGPL-3
"""


class Store:
    def order(self, id):
        """{'id', 'key' (order key), 'total' (decimal string), 'currency', 'needs_payment' (bool), 'paid' (bool: already
        paid or being fulfilled), 'status' (a name for notes), optionally 'number' (the reference customers see)} or None."""
        raise NotImplementedError

    def usd_rate(self, currency):
        """US dollars per one unit of currency, as a decimal string, or None when no rate can be had right now."""
        raise NotImplementedError

    def last_payment(self, order_id):
        """The newest payment made for the order: {'payment_id', 'amount_usd', 'amount', 'currency', 'created_at'} or None."""
        raise NotImplementedError

    def save_payment(self, order_id, payment_id, amount_usd, amount, currency, now):
        raise NotImplementedError

    def claim(self, payment_id):
        """Atomically mark a payment as handled. True only for the one caller that gets to record it."""
        raise NotImplementedError

    def unclaim(self, payment_id):
        """Undo claim() when recording failed, so a retried webhook can try again."""
        raise NotImplementedError

    def complete(self, order_id, payment_id, note):
        """Mark the order paid with the payment id as the transaction id."""
        raise NotImplementedError

    def hold(self, order_id, note):
        """Put the order aside for the merchant to look at, with a note saying why."""
        raise NotImplementedError

    def note(self, order_id, note):
        """A private note on the order."""
        raise NotImplementedError

    def log(self, level, message, context=None):
        raise NotImplementedError
