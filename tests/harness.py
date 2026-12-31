"""A tiny test runner shaped like the PHP plugins' one: t(name, fn), eq(a, b)."""
import traceback

results = {'pass': 0, 'fail': 0}


def t(name):
    def wrap(fn):
        try:
            fn()
            results['pass'] += 1
            print('ok   ' + name)
        except Exception as e:  # noqa: BLE001
            results['fail'] += 1
            line = traceback.extract_tb(e.__traceback__)[-1].lineno
            print('FAIL %s: %s @%s' % (name, e, line))
        return fn
    return wrap


def eq(a, b, m=''):
    if a != b or type(a) is not type(b):
        raise AssertionError((m + ': ' if m else '') + '%r != %r' % (a, b))


def raises_msg(fn, pattern, exc=Exception):
    import re
    try:
        fn()
    except exc as e:
        if not re.search(pattern, str(e)):
            raise AssertionError('wrong message: %s' % e)
        return
    raise AssertionError('did not raise')
