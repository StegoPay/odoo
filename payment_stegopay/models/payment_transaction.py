# License: LGPL-3
import time

from odoo import api, models
from odoo.tools import urls

from .. import odoo_store
from ..core import logic
from ..odoo_store import CODE


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _get_specific_rendering_values(self, processing_values):
        """Start (or reuse) the transaction's crypto payment and send the customer to its hosted checkout."""
        if self.provider_code != CODE:
            return super()._get_specific_rendering_values(processing_values)

        provider = self.provider_id.sudo()
        s = logic.settings(provider._stegopay_options())
        base = provider.get_base_url()
        back = urls.urljoin(base, self.landing_route) if self.landing_route else base
        try:
            checkout = logic.start_payment(self.id, {
                'success': urls.urljoin(base, '/payment/status'),   # Odoo's own status page; it confirms the order
                'cancel': back,                                     # the page the customer paid from
            }, s, provider._stegopay_client(s), provider._stegopay_store(), int(time.time()))
        except logic.CustomerError as error:
            self._set_error(str(error))
            return {}
        return {'api_url': checkout}

    @api.model
    def _extract_reference(self, provider_code, payment_data):
        if provider_code != CODE:
            return super()._extract_reference(provider_code, payment_data)
        return payment_data.get('reference')

    def _extract_amount_data(self, payment_data):
        if self.provider_code != CODE:
            return super()._extract_amount_data(payment_data)
        return odoo_store.extract_amount_data(payment_data)

    def _apply_updates(self, payment_data):
        if self.provider_code != CODE:
            return super()._apply_updates(payment_data)
        odoo_store.apply_updates(self, payment_data)
