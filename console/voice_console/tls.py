"""The console's own connections out (Google's speech recognition, Open-Meteo, the prices, GStreamer's download),
checked against the computer's own certificate store where truststore is installed (Windows).

A clean Windows holds only some root certificates and fetches the others when its own verifier first meets them;
Python's ssl reads the store as it is and never asks, so it refused gstreamer.freedesktop.org on a clean Windows 11
(CERTIFICATE_VERIFY_FAILED, measured 2026-11-04). truststore checks with Windows' own verifier, which fetches them.
Only client connections: the phone's and the helper's servers keep their own ssl contexts."""

from __future__ import annotations

import ssl
import urllib.request


def client_context() -> ssl.SSLContext:
    """A context for connecting out: the system's verifier through truststore when it is there, else Python's."""
    try:
        import truststore
    except ImportError:
        return ssl.create_default_context()
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def urlopen(url, timeout: float):
    """urllib's urlopen with client_context(): `url` a string or a urllib Request."""
    return urllib.request.urlopen(url, timeout=timeout, context=client_context())
