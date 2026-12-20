"""Read Windows proxy settings without exposing strings from the registry."""

import ctypes
from ctypes import wintypes


class CurrentUserProxy(ctypes.Structure):
    _fields_ = [
        ("auto_detect", wintypes.BOOL),
        ("pac_url", ctypes.c_void_p),
        ("proxy", ctypes.c_void_p),
        ("bypass", ctypes.c_void_p),
    ]


class DefaultWinHttpProxy(ctypes.Structure):
    _fields_ = [
        ("access_type", wintypes.DWORD),
        ("proxy", ctypes.c_void_p),
        ("bypass", ctypes.c_void_p),
    ]


USER_SOURCE = "Windows WinHttpGetIEProxyConfigForCurrentUser"
DEFAULT_SOURCE = "Windows WinHttpGetDefaultProxyConfiguration"
WINHTTP_ACCESS_TYPE_NO_PROXY = 1
WINHTTP_ACCESS_TYPE_NAMED_PROXY = 3


def read_settings(function, config, source, free, string_fields, summarize):
    function.argtypes = [ctypes.POINTER(type(config))]
    function.restype = wintypes.BOOL
    try:
        if not function(ctypes.byref(config)):
            return {"status": "unknown", "source": source,
                    "detail": f"Windows API 返回错误 {ctypes.get_last_error()}"}
        return {"source": source, **summarize(config)}
    finally:
        for field in string_fields:
            pointer = getattr(config, field)
            if pointer:
                free(pointer)


def summarize_user(config):
    flags = {"manual_proxy": bool(config.proxy), "pac": bool(config.pac_url),
             "auto_detect": bool(config.auto_detect)}
    return {"status": "configured" if any(flags.values()) else "not_configured", **flags}


def summarize_default(config):
    # This API reports legacy defaults, not advanced or per-session settings.
    if config.access_type == WINHTTP_ACCESS_TYPE_NAMED_PROXY and config.proxy:
        return {"status": "configured", "mode": "named_proxy"}
    if config.access_type == WINHTTP_ACCESS_TYPE_NO_PROXY and not config.proxy:
        return {"status": "not_configured", "mode": "no_default_proxy"}
    return {"status": "unknown", "detail": "WinHTTP 默认代理模式无法识别"}


def windows_proxy_checks():
    try:
        system_directory_only = 0x00000800  # LOAD_LIBRARY_SEARCH_SYSTEM32
        winhttp = ctypes.WinDLL("winhttp.dll", use_last_error=True, winmode=system_directory_only)
        free = ctypes.WinDLL("kernel32.dll", winmode=system_directory_only).GlobalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
    except (AttributeError, OSError):
        return {
            name: {"status": "unknown", "source": source, "detail": "无法加载 Windows 网络接口"}
            for name, source in (("windows_user_proxy", USER_SOURCE),
                                 ("windows_winhttp_default", DEFAULT_SOURCE))
        }
    return {
        "windows_user_proxy": read_settings(
            winhttp.WinHttpGetIEProxyConfigForCurrentUser, CurrentUserProxy(), USER_SOURCE,
            free, ("pac_url", "proxy", "bypass"), summarize_user,
        ),
        "windows_winhttp_default": read_settings(
            winhttp.WinHttpGetDefaultProxyConfiguration, DefaultWinHttpProxy(), DEFAULT_SOURCE,
            free, ("proxy", "bypass"), summarize_default,
        ),
    }
