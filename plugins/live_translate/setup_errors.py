"""User-facing model preparation failures, without exception payloads or local paths."""
import errno
from http.client import IncompleteRead
import re
import socket
import ssl
from urllib.error import HTTPError, URLError


class DownloadFailure(Exception):
    """Safe display message built at the download boundary from known asset metadata."""


def failure_hint(error):
    if isinstance(error, HTTPError):
        if error.code == 407:
            return '代理要求身份验证（HTTP 407）。请检查系统代理设置后重试。'
        if error.code in (429, 503):
            return f'下载服务暂时繁忙（HTTP {error.code}）。请稍后重试。'
        if error.code in (401, 403, 404):
            return f'下载源未提供此文件（HTTP {error.code}）。可使用已有模型，或将此提示反馈给维护者。'
        return f'下载服务返回 HTTP {error.code}。请稍后重试。'
    cause = error.reason if isinstance(error, URLError) else error
    if isinstance(error, URLError) and isinstance(cause, OSError):
        tunnel = re.match(r'^Tunnel connection failed: ([1-5]\d\d)\b', str(cause))
        if tunnel:
            if tunnel[1] == '407':
                return '代理要求身份验证（HTTP 407）。请检查系统代理设置后重试。'
            return f'代理拒绝建立 HTTPS 连接（HTTP {tunnel[1]}）。请检查代理设置后重试。'
    if isinstance(cause, ssl.SSLCertVerificationError):
        return '服务器证书验证失败。请核对系统时间与系统信任的证书后重试。'
    if isinstance(cause, ssl.SSLError):
        return '安全连接（TLS）握手失败。请检查网络与代理的 HTTPS 设置后重试。'
    if isinstance(cause, socket.gaierror):
        return '域名解析失败。请检查 DNS 和系统代理设置后重试。'
    if isinstance(cause, TimeoutError):
        return '网络请求超时。请稍后重试，或切换网络后重试。'
    if isinstance(cause, (ConnectionError, IncompleteRead)):
        return '下载连接中断。请检查网络或代理连接后重试。'
    if isinstance(error, URLError):
        return '无法连接下载服务。请检查网络与系统代理后重试。'
    if isinstance(error, PermissionError):
        return '保存位置拒绝读写。请关闭占用文件的程序或选择可写目录后重试。'
    if isinstance(error, OSError) and (error.errno == errno.ENOSPC or getattr(error, 'winerror', None) == 112):
        return '磁盘空间不足。请释放空间或选择其他磁盘后重试。'
    if isinstance(error, ValueError):
        message = str(error).lower()
        if 'checksum' in message:
            return '文件校验失败。请重试下载，或选用已验证的模型文件。'
        if 'range' in message:
            return '服务器返回的分段与请求不符。请稍后重试或使用已有模型。'
        if message == 'unexpected model download size':
            return '下载文件大小与预期不符。请重试下载，或使用已有模型。'
        if message == 'model setup requires the windows x64 cpython 3.12 host':
            return '请在使用 CPython 3.12 的 Windows 64 位宿主中准备模型。'
    return '请确认保存位置可写后重试；若仍失败，请将此提示反馈给维护者。'
