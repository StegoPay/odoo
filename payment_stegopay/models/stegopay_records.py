# License: LGPL-3
from odoo import fields, models


class StegopayPayment(models.Model):
    """The crypto payments started for transactions (to reuse an open checkout). Written with SQL by OdooStore."""
    _name = 'stegopay.payment'
    _description = 'Crypto payment started'
    _log_access = False

    payment_id = fields.Char(required=True, index=True)
    tx_id = fields.Integer(required=True, index=True)
    amount_usd = fields.Char(required=True)
    amount = fields.Char(required=True)
    currency = fields.Char(required=True)
    created_at = fields.Integer(required=True)

    _payment_id_uniq = models.Constraint('UNIQUE(payment_id)', 'A payment is saved once.')


class StegopayClaim(models.Model):
    """One row per payment already applied: the unique key makes applying a payment happen once, however often its
    webhook repeats. Written with SQL by OdooStore."""
    _name = 'stegopay.claim'
    _description = 'Crypto payment applied'
    _log_access = False

    payment_id = fields.Char(required=True)
    claimed_at = fields.Integer(required=True)

    _payment_id_uniq = models.Constraint('UNIQUE(payment_id)', 'A payment is applied once.')
