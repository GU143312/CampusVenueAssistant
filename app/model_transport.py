"""Campus Venue Assistant — Gu LanTian, Sun HaoJun, Liu Chang.
Use the existing OS/environment proxy without changing machine settings.
"""
import os
import sys
import urllib.request
from urllib.parse import urlparse
from urllib.request import getproxies, proxy_bypass

import httpx
from openai import AsyncOpenAI


def model_client(api_key, *, base_url="https://api.openai.com/v1"):
    # Provider routing is explicit: never send a DeepSeek key to an ambient URL.
    if base_url not in ("https://api.openai.com/v1", "https://api.deepseek.com"):
        raise ValueError("Unsupported provider endpoint")
    endpoint = urlparse(base_url)
    # urllib understands Windows Internet Settings; httpx alone only reads env.
    proxies = getproxies()
    # A NO_PROXY-only environment makes urllib skip the Windows registry.
    # Preserve explicit environment proxies; otherwise fill from OS settings.
    if sys.platform == "win32" and not any(k in proxies for k in ("http", "https", "all")):
        proxies = urllib.request.getproxies_registry() | proxies
    proxy = None if proxy_bypass(endpoint.hostname or "") else proxies.get(endpoint.scheme, proxies.get("all"))
    transport = httpx.AsyncClient(proxy=proxy, timeout=45) if proxy else None
    return AsyncOpenAI(api_key=api_key, base_url=base_url, max_retries=0, timeout=45, http_client=transport)
