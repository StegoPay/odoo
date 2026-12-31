"""The StegoPay API, as this module uses it. Keys stay on the server: nothing here reaches the browser.

License: LGPL-3
"""
import json
import re
import urllib.error
import urllib.request

from . import logic

_PID = re.compile(r'^pay_[A-Za-z0-9_-]{1,36}$')


class ApiError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _urllib_transport(method, url, headers, body):
    req = urllib.request.Request(url, method=method, data=None if body is None else body.encode(),
                                 headers=dict(h.split(': ', 1) for h in headers))
    try:
        with _opener.open(req, timeout=20) as r:
            return r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')
    except (urllib.error.URLError, OSError) as e:
        raise ApiError("couldn't reach StegoPay: %s" % getattr(e, 'reason', e))


class Client:
    def __init__(self, base, key, transport=None):
        """transport: fn(method, url, headers list, body str|None) -> (status, raw body)."""
        self.base = base.rstrip('/')
        self.key = key
        self.transport = transport or _urllib_transport

    def create_payment(self, body):
        return self._call('POST', '/v1/payments', body)

    def get_payment(self, payment_id):
        if not isinstance(payment_id, str) or not _PID.match(payment_id):
            raise ApiError('bad payment id')
        return self._call('GET', '/v1/payments/' + payment_id)

    def _call(self, method, path, body=None):
        if self.key == '':
            raise ApiError('no StegoPay API key set for this mode')
        headers = ['Authorization: Bearer ' + self.key, 'Content-Type: application/json', 'Accept: application/json',
                   'User-Agent: %s/%s' % (logic.AGENT, logic.VERSION)]
        raw_body = None if body is None else json.dumps(body, separators=(',', ':'))
        status, raw = self.transport(method, self.base + path, headers, raw_body)
        try:
            data = json.loads(raw or '')
        except ValueError:
            data = None
        if status < 200 or status >= 300 or not isinstance(data, dict):
            msg = str(data.get('error') or data.get('detail') or 'error') if isinstance(data, dict) else 'no answer'
            raise ApiError('StegoPay answered HTTP %s: %s' % (status, msg[:300]), int(status))
        return data
