"""Select the model downloader's proxy without changing the host's global opener."""
from contextlib import contextmanager
from http.client import HTTPException
import ssl
import urllib.error
import urllib.request


class DownloadProxyHandler(urllib.request.ProxyHandler):
    def __init__(self):
        environment = urllib.request.getproxies_environment()
        self.route = None
        routes = {scheme: environment.get(scheme) or environment.get('all') for scheme in ('http', 'https')}
        self.system_schemes = set()
        if not all(routes.values()) and hasattr(urllib.request, 'getproxies_registry'):
            system = urllib.request.getproxies_registry()
            for scheme in routes:
                if not routes[scheme] and system.get(scheme):
                    routes[scheme] = system[scheme]
                    self.system_schemes.add(scheme)
        super().__init__({scheme: address for scheme, address in routes.items() if address})

    def http_request(self, request):
        self.route = 'direct'
        return request

    https_request = http_request

    def proxy_open(self, req, proxy, scheme):
        if scheme in self.system_schemes and urllib.request.proxy_bypass_registry(req.host):
            return None
        # The standard handler also checks NO_PROXY for each request, including redirects.
        result = super().proxy_open(req, proxy, scheme)
        if req.has_proxy() or req.has_header('Proxy-authorization') or req._tunnel_host:
            self.route = 'system' if scheme in self.system_schemes else 'environment'
        return result


class DownloadRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            redirected.remove_header('Proxy-authorization')
        return redirected


@contextmanager
def open_download(request, timeout):
    routing = DownloadProxyHandler()
    opener = urllib.request.build_opener(routing, DownloadRedirectHandler())
    try:
        with opener.open(request, timeout=timeout) as response:
            yield response
    except (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError, HTTPException) as error:
        if routing.route:
            error.download_route = routing.route
        raise
