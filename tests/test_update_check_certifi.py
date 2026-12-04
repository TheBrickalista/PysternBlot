# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
The update check without certifi (an environment installed without
PysternBlot's declared dependencies): it uses the system trust store instead
of reporting a certificate problem; a TLS failure there is still a TLS
failure. With certifi, its bundle is used as before.
"""

from __future__ import annotations

import builtins
import ssl
import urllib.error
from unittest.mock import patch

import pytest

from pysternblot import update_check


@pytest.fixture
def no_certifi(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "certifi":
            raise ModuleNotFoundError("No module named 'certifi'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)


def test_without_certifi_uses_the_system_store(no_certifi):
    with patch.object(update_check.ssl, "create_default_context",
                      wraps=ssl.create_default_context) as make:
        ctx = update_check.build_ssl_context()
    make.assert_called_once_with()                             # no cafile: the system store
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname


def test_without_certifi_the_check_proceeds(no_certifi):
    body = b'{"tag_name": "v9.9.9"}'

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, _n):
            return body

    with patch.object(update_check.urllib.request, "urlopen", return_value=_Resp()) as urlopen:
        assert update_check.fetch_latest_release() == "v9.9.9"
    assert isinstance(urlopen.call_args.kwargs["context"], ssl.SSLContext)


def test_without_certifi_a_tls_failure_is_still_tls(no_certifi):
    err = urllib.error.URLError(ssl.SSLCertVerificationError("certificate verify failed"))
    with patch.object(update_check.urllib.request, "urlopen", side_effect=err), \
            pytest.raises(update_check.UpdateCheckError) as exc:
        update_check.fetch_latest_release()
    assert exc.value.category == update_check.CATEGORY_TLS


def test_with_certifi_its_bundle_is_used():
    import certifi

    with patch.object(update_check.ssl, "create_default_context") as make:
        update_check.build_ssl_context()
    make.assert_called_once_with(cafile=certifi.where())
