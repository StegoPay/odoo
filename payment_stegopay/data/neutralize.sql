-- a copied database must not take live crypto payments
UPDATE payment_provider
   SET stegopay_live_api_key = NULL,
       stegopay_live_webhook_secret = NULL
 WHERE code = 'stegopay';
