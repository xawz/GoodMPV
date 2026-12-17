"""Pictures the interface loads from the internet (Simkl posters, episode stills) are kept on disk,
so opening GoodMPV again shows them at once and doesn't download them again."""
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkRequest
from PySide6.QtQml import QQmlNetworkAccessManagerFactory


class _Manager(QNetworkAccessManager):
    def createRequest(self, op, request, data=None):
        req = QNetworkRequest(request)
        # a poster at a given address never changes: use the saved copy whatever the server says
        req.setAttribute(QNetworkRequest.CacheLoadControlAttribute, QNetworkRequest.PreferCache)
        req.setAttribute(QNetworkRequest.CacheSaveControlAttribute, True)
        return super().createRequest(op, req, data)


class _Factory(QQmlNetworkAccessManagerFactory):
    def __init__(self, folder):
        super().__init__()
        self._folder = folder

    def create(self, parent):
        nam = _Manager(parent)
        cache = QNetworkDiskCache(nam)
        cache.setCacheDirectory(self._folder)
        cache.setMaximumCacheSize(300 * 1024 * 1024)       # oldest pictures go first past 300 MB
        nam.setCache(cache)
        return nam


def install(engine, folder):
    f = _Factory(folder)
    engine.setNetworkAccessManagerFactory(f)
    engine._goodmpvNetFactory = f          # keep it alive as long as the engine
