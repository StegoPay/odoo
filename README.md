# Crypto payments for Odoo (StegoPay)

A payment provider for Odoo 19 Community and Enterprise. Customers pay in crypto on a hosted checkout; the money goes
straight to your own wallets (your StegoPay signer holds the keys). Transactions are confirmed only from signed
webhooks, after the payment is read back through the API with your key.

> **Beta.** Tested end to end in a real Odoo 19.0 database (PostgreSQL 18, EUR company currency, quotation paid from
> the customer portal) against StegoPay in test mode. No real-money run yet: start in Test mode and tell us what breaks.

## Install
1. Copy the `payment_stegopay` folder into your addons path (or add this repository to `addons_path`).
2. **Apps**: update the apps list, then install **Payment Provider: Cryptocurrency (StegoPay)**.
3. **Accounting / Website > Configuration > Payment Providers**: open **Cryptocurrency**.
4. Paste your test API key. In the StegoPay dashboard set the webhook URL to the one shown on the provider
   (`https://<your Odoo>/payment/stegopay/webhook`) and paste its signing secret. Test and live webhooks can share it.
5. Set the state to **Test mode** and publish it. Pay a test order, check it is confirmed, then add your live keys and
   set the state to **Enabled**.

Customers see the payment method as **Cryptocurrency**, and the provider is named Cryptocurrency too (its name can
show on payment method lines). Under the method there is a small, muted "Powered by StegoPay" line that links to
stegopay.com; it is on by default, and unticking *Powered by* on the provider hides it. Odoo's own "Secured by" line
stays hidden. The page they pay on is StegoPay's hosted checkout.

## Settings
| Setting | |
|---|---|
| State | Odoo's own switch: **Test mode** starts payments with the test key, **Enabled** with the live key. Webhooks are checked against both secrets. |
| Test / live API key and webhook signing secret | from the StegoPay dashboard; readable by administrators only |
| Accept late payments | on (default): a payment that arrives in full after its 30-minute price quote ran out is accepted; off: the transaction is put aside for you |
| Powered by | on (default): the small "Powered by StegoPay" line under the payment method; off: hidden |

## What happens when
Each time a customer pays (shop checkout, quotation or invoice in the portal, payment link), Odoo makes a transaction;
the module starts a hosted checkout for it (USD 0.50 minimum) and sends the customer there. Leaving the checkout brings
them back to the page they paid from; paying brings them to Odoo's payment status page.

| StegoPay says | Transaction |
|---|---|
| payment seen, confirming | internal note on the order / invoice |
| paid | **Confirmed**, provider reference = the payment id; Odoo then confirms the quotation, creates the payment and reconciles the invoice as for any provider |
| paid after the 30-minute price quote | as paid, or put aside if *Accept late payments* is off |
| paid twice (two payments for one transaction, even for another amount) | note to refund the extra one; nothing else changes |
| paid, but the transaction amount changed | put aside, with the difference |
| paid for a transaction already cancelled or in error | note and a log line: refund it or keep it and fulfil the order |
| ended short | put aside: ask for the rest or refund |
| expired, nothing paid | internal note |

"Put aside" means the transaction goes to **Error** and the customer sees "Your crypto payment needs a check by the
shop"; the detail is an internal note on the order or invoice. Register the payment by hand once you have checked it.

Each payment is applied once, however often its webhook repeats (a unique key in the module's own table). A webhook
that could not be handled (the API could not be reached) is answered with an error, so StegoPay sends it again.

## Currencies
Payments are priced in US dollars. The transaction's own currency is converted with the European Central Bank's daily
rate from frankfurter.dev, cached for an hour per worker; Odoo keeps its own currency and amount.

## Refunds
Not supported from Odoo: send them from your own wallet, then record the refund in Odoo.

## Tests
```
python3 tests/run.py      # no Odoo needed
```
The shared logic, ported from the PHP plugins, against a fake store and API (24 tests, the same cases as the other
StegoPay plugins), and the Odoo adapter against stand-ins for `payment.transaction` (Odoo's `_process` /
`_validate_amount` / state rules, calling this module's hooks) and the database cursor (in-memory SQLite that aborts on
a failed statement like PostgreSQL) (13 tests). `tests/e2e/send_webhooks.py` runs the webhook checks against a local
Odoo and the StegoPay test API.

## License
LGPL-3, the licence of Odoo Community itself. See [LICENSE](LICENSE).
