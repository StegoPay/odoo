# License: LGPL-3
import logging

from odoo import api, fields, models
from odoo.tools import urls

from ..core.client import Client
from ..odoo_store import CODE, OdooStore

_logger = logging.getLogger(__name__)

WEBHOOK_ROUTE = '/payment/stegopay/webhook'


class PaymentProvider(models.Model):
    _inherit = 'payment.provider'

    code = fields.Selection(selection_add=[(CODE, 'StegoPay')], ondelete={CODE: 'set default'})
    stegopay_live_api_key = fields.Char(string="Live API key", copy=False, groups='base.group_system')
    stegopay_live_webhook_secret = fields.Char(string="Live webhook signing secret", copy=False, groups='base.group_system')
    stegopay_test_api_key = fields.Char(string="Test API key", copy=False, groups='base.group_system')
    stegopay_test_webhook_secret = fields.Char(string="Test webhook signing secret", copy=False, groups='base.group_system')
    stegopay_accept_late = fields.Boolean(
        string="Accept late payments", default=True,
        help="Yes: a payment that arrives in full after its 30-minute price quote ran out is accepted as usual. "
             "No: the transaction is put aside for you to check.")
    stegopay_powered_by = fields.Boolean(
        string="Powered by", default=True,
        help="Show a small \"Powered by StegoPay\" line under the payment method on the payment form.")
    # Not in the form: for local tests against a StegoPay engine on 127.0.0.1 only (see core/logic.py).
    stegopay_api_base = fields.Char(copy=False, groups='base.group_system')
    stegopay_webhook_url = fields.Char(string="Webhook URL", compute='_compute_stegopay_webhook_url')

    @api.depends('code')
    def _compute_stegopay_webhook_url(self):
        for provider in self:
            provider.stegopay_webhook_url = urls.urljoin(provider.get_base_url(), WEBHOOK_ROUTE) if provider.code == CODE else False

    def _get_default_payment_method_codes(self):
        self.ensure_one()
        if self.code != CODE:
            return super()._get_default_payment_method_codes()
        return {'cryptocurrency'}

    # === StegoPay === #

    def _stegopay_options(self):
        """The provider's settings, named as the shared logic expects them. Test mode is Odoo's own Test state."""
        self.ensure_one()
        p = self.sudo()
        return {
            'test_mode': 'yes' if p.state == 'test' else 'no',
            'live_api_key': p.stegopay_live_api_key or '',
            'live_webhook_secret': p.stegopay_live_webhook_secret or '',
            'test_api_key': p.stegopay_test_api_key or '',
            'test_webhook_secret': p.stegopay_test_webhook_secret or '',
            'accept_late': 'yes' if p.stegopay_accept_late else 'no',
            'api_base': p.stegopay_api_base or '',
        }

    def _stegopay_client(self, s):
        return Client(s['api'], s['key'])

    def _stegopay_store(self):
        self.ensure_one()
        provider = self.sudo()
        env = provider.env
        Tx = env['payment.transaction'].sudo()

        def find_tx(tx_id):
            tx = Tx.browse(int(tx_id)).exists()
            return tx if tx and tx.provider_id == provider else None

        def post(tx, text):
            docs = []
            for field in ('sale_order_ids', 'invoice_ids'):
                if field in tx._fields:
                    docs += list(tx[field])
            for doc in docs:
                doc.message_post(body=text, subtype_xmlid='mail.mt_note')
            _logger.info('Cryptocurrency payments: %s: %s', tx.reference, text)

        def after_paid():
            cron = env.ref('payment.cron_post_process_payment_tx', raise_if_not_found=False)
            if cron:
                cron._trigger()

        secret = env['ir.config_parameter'].sudo().get_param('database.secret') or ''
        return OdooStore(find_tx, env.cr, secret, post, _logger, after_paid)
