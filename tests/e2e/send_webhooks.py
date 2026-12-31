"""E2E against the real StegoPay test API and a local store's webhook URL.
Usage: python3 tests/e2e/send_webhooks.py <webhook url> <payment id>. Keys come from the environment and are never printed."""
import hashlib, hmac, json, os, sys, time, urllib.request, urllib.error

API = "https://api.stegopay.com"
KEY = os.environ["STEGOPAY_TEST_KEY"]
SECRET = os.environ["STEGOPAY_TEST_WEBHOOK_SECRET"]
url, pid = sys.argv[1], sys.argv[2]

def api(method, path, body=None):
    req = urllib.request.Request(API + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json", "User-Agent": "stegopay-e2e"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:200]

def hook(type_, secret=SECRET, offset=0):
    ts = str(int(time.time()) + offset)
    body = json.dumps({"event_id": "evt_e2e%d" % time.time_ns(), "type": type_, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "data": {"payment_id": pid, "status": type_[8:]}}, separators=(",", ":"))
    sig = hmac.new(secret.encode(), (ts + "." + body).encode(), hashlib.sha256).hexdigest()
    req = urllib.request.Request(url, method="POST", data=body.encode(),
                                 headers={"Content-Type": "application/json", "X-Stego-Timestamp": ts, "X-Stego-Signature": sig})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode()[-120:].strip()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[-120:].strip()

steps = sys.argv[3].split(",") if len(sys.argv) > 3 else ["read", "badsig", "stale", "early", "pay", "paid", "repeat"]
for s in steps:
    if s == "read":
        st, p = api("GET", "/v1/payments/" + pid)
        print("read", st, json.dumps({k: p.get(k) for k in ("status", "amount_usd", "metadata", "description")} if isinstance(p, dict) else p))
    elif s == "badsig":
        print("bad signature ->", *hook("payment.paid", secret="whsec_not_it"))
    elif s == "stale":
        print("stale timestamp (-400 s) ->", *hook("payment.paid", offset=-400))
    elif s == "early":
        print("paid webhook while still open ->", *hook("payment.paid"))
    elif s == "pay":
        st, p = api("POST", "/v1/test/payments/%s/pay" % pid, {})
        print("test pay", st, p.get("status") if isinstance(p, dict) else p)
        st, p = api("GET", "/v1/payments/" + pid)
        print("read back", st, p.get("status") if isinstance(p, dict) else p, p.get("asset") if isinstance(p, dict) else "")
    elif s == "paid":
        print("paid webhook ->", *hook("payment.paid"))
    elif s == "repeat":
        print("repeat paid webhook ->", *hook("payment.paid"))
        print("repeat again ->", *hook("payment.paid"))
    elif s.startswith("type:"):
        print(s[5:], "->", *hook(s[5:]))
