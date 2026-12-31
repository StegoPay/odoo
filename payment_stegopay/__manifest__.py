# License: LGPL-3
{
    'name': 'Payment Provider: Cryptocurrency (StegoPay)',
    'version': '19.0.1.0.0',
    'category': 'Accounting/Payment Providers',
    'sequence': 350,
    'summary': "Crypto payments on a hosted checkout, paid straight to the merchant's own wallets.",
    'description': " ",
    'author': 'StegoPay',
    'website': 'https://stegopay.com',
    'depends': ['payment'],
    'data': [
        'security/ir.model.access.csv',
        'views/payment_stegopay_templates.xml',
        'views/payment_provider_views.xml',
        'data/payment_method_data.xml',
        'data/payment_provider_data.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'license': 'LGPL-3',
}
