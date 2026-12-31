# License: LGPL-3
import time

from odoo import http
from odoo.http import request

from ..core import logic
from ..models.payment_provider import WEBHOOK_ROUTE
from ..odoo_store import CODE


class StegopayController(http.Controller):

    @http.route(WEBHOOK_ROUTE, type='http', auth='public', methods=['POST'], csrf=False, save_session=False)
    def stegopay_webhook(self, **_kwargs):
        """StegoPay's signed webhooks. Answers 2xx once handled; anything else is retried by StegoPay."""
        hr = request.httprequest
        raw = hr.get_data(as_text=False).decode('utf-8', 'replace')
        ts = hr.headers.get('X-Stego-Timestamp')
        sig = hr.headers.get('X-Stego-Signature')
        now = int(time.time())
        code, text = 401, 'bad signature'
        for provider in request.env['payment.provider'].sudo().search([('code', '=', CODE)]):
            s = logic.webhook_mode(provider._stegopay_options(), raw, ts, sig, now)
            if s is not None:
                code, text = logic.webhook(raw, ts, sig, s, provider._stegopay_client(s), provider._stegopay_store(), now)
                break
        return request.make_response(text, headers=[('Content-Type', 'text/plain; charset=utf-8'),
                                                    ('Cache-Control', 'no-store')], status=code)
