"""These tests also run without changedetection.io, on each version of Python. These are the only things they need of it."""
import sys
import types

try:
    import changedetectionio.plugin_api  # noqa: F401
except ModuleNotFoundError as e:
    if e.name != 'changedetectionio':
        raise

    class UrlFetchFailed(Exception):
        def __init__(self, url, message, too_large=False):
            self.url = url
            self.too_large = too_large
            super().__init__(message)

    class BrowserConnectError(Exception):
        def __init__(self, msg):
            self.msg = msg

    app = types.ModuleType('changedetectionio')
    app.plugin_api = types.ModuleType('changedetectionio.plugin_api')
    app.plugin_api.UrlFetchFailed = UrlFetchFailed
    app.plugin_api.BrowserConnectError = BrowserConnectError
    sys.modules.update({'changedetectionio': app, 'changedetectionio.plugin_api': app.plugin_api})
