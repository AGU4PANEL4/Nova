import base64
import json
import os
import tempfile
import unittest
from pathlib import Path

from nova.companion import cloud, cloudfiles


class CloudFiles(unittest.TestCase):
    def test_sube_cifrado_por_trozos(self):
        key = base64.urlsafe_b64encode(os.urandom(32)).decode()
        sent = []
        data = os.urandom(cloudfiles.CHUNK + 5)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "foto.jpg"
            path.write_bytes(data)
            self.assertTrue(cloudfiles.upload(path, {"url": "https://x", "token": "t", "key": key}, lambda _c, m, p, b: sent.append((p, b))))
        fid = sent[-1][0].split("/")[-1]
        out = b""
        for n, (_, blob) in enumerate(sent[:-1]):
            raw = base64.b64decode(blob)
            out += cloud._aes(key).decrypt(raw[:12], raw[12:], f"nova-file:{fid}:{n}:2".encode())
        self.assertEqual(out, data)
        self.assertEqual(json.loads(sent[-1][1])["parts"], 2)
