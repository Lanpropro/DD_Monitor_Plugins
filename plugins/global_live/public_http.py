"""Read-only public requests and official URL checks. No login session is shared."""
import os
import ssl
import sys
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter


class _WindowsTrustAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        kwargs['ssl_context'] = ssl.create_default_context()
        return super().init_poolmanager(*args, **kwargs)

    def proxy_manager_for(self, proxy, **kwargs):
        context = self.poolmanager.connection_pool_kw['ssl_context']
        kwargs['ssl_context'] = context
        if urlsplit(proxy).scheme == 'https':
            kwargs['proxy_ssl_context'] = context
        return super().proxy_manager_for(proxy, **kwargs)


def configure_twitch_tls(session):
    # Only equip fresh public Twitch sessions. Respect explicit CA bundles and custom adapters.
    if sys.platform != 'win32' or session.verify is not True:
        return
    if session.trust_env and (os.environ.get('REQUESTS_CA_BUNDLE') or os.environ.get('CURL_CA_BUNDLE')):
        return
    if type(session.adapters.get('https://')) is HTTPAdapter:
        session.mount('https://', _WindowsTrustAdapter())


def public_request(method, url, **kwargs):
    for attempt in range(2):
        response = None
        try:
            response = getattr(requests, method)(url, **kwargs)
            response.raise_for_status()
            return response
        except requests.RequestException:
            if response is not None:
                response.close()
            if attempt:
                raise


def official_url(text, hosts):
    parts = urlsplit(text)
    if (parts.scheme not in ("http", "https") or parts.hostname not in hosts or
            parts.username or parts.password or parts.port not in (None, 80, 443)):
        raise ValueError("请使用平台官方直播链接")
    return parts


def image_url(value, hosts):
    parts = urlsplit(str(value or ""))
    host = parts.hostname or ""
    return str(value) if (parts.scheme == "https" and not parts.username and not parts.password and
        any(host == domain or host.endswith("." + domain) for domain in hosts)) else ""


def thumbnail(data, hosts):
    choices = sorted(data.get("thumbnails", []), key=lambda item: item.get("width", 0), reverse=True)
    return next((url for item in choices if (url := image_url(item.get("url"), hosts))), "")
