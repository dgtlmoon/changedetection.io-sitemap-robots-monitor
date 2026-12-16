"""changedetection.io looks in here for what belongs to the History page: /diff/<uuid>/processor-asset/<name>.

The page itself is the normal one, there is no render() here. That address is also open to who may see the History page without
a password ("share access"), like the tab that uses it."""


def get_asset(asset_name, watch, datastore, request):
    if asset_name == 'pages':
        from . import pages
        found = pages.html(watch, datastore, request.args)
        if found is not None:
            return found, 'text/html; charset=utf-8', 'no-store'
    return None
