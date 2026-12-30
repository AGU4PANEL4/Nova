import unittest

from nova.companion import appdownload as ad


def rel(tag, name="a/b", **kw):
    return {"tag_name": tag, "assets": [{"browser_download_url": f"https://github.com/{name}/releases/download/{tag}/nova.apk"}], **kw}


class AppDownload(unittest.TestCase):
    def test_elige_la_app_mas_alta(self):
        got = ad.pick([rel("app-v1.2.0"), rel("app-v1.10.0"), rel("v9.0.0"), rel("app-v2.0.0", prerelease=True)], "a/b")
        self.assertEqual(got[0], "1.10.0")

    def test_rechaza_apk_de_otro_repositorio(self):
        self.assertIsNone(ad.pick([rel("app-v1.0.0", name="x/y")], "a/b"))

    def test_sin_internet_da_la_pagina(self):
        def boom(*a, **k):
            raise OSError
        self.assertTrue(ad.latest(boom)[0].endswith("/releases"))
