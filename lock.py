"""Encryption for everything this repository stores.

The repository can be public: results, ideas and the channel library are saved
only in encrypted form. The web page decrypts them in your browser with the same
password, which never leaves your device.

Scheme: key = PBKDF2-SHA256(password, salt, 310,000 rounds); data = AES-256-GCM(gzip(json)).
The salt (not secret) lives in docs/data/salt.json so the browser can derive the same key.
"""
import base64
import gzip
import hashlib
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ITER = 310000


def b64(b):
    return base64.b64encode(b).decode()


class Lock:
    def __init__(self, root, password):
        if not password:
            raise SystemExit("No RADAR_PASSWORD secret. Add it in Settings > Secrets and variables > Actions.")
        p = os.path.join(root, "docs", "data", "salt.json")
        if os.path.exists(p):
            salt = base64.b64decode(json.load(open(p))["salt"])
        else:
            salt = os.urandom(16)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            json.dump({"salt": b64(salt), "iter": ITER, "kdf": "PBKDF2-SHA256", "cipher": "AES-256-GCM of gzip(json)"},
                      open(p, "w"))
        self.root = root
        self.aes = AESGCM(hashlib.pbkdf2_hmac("sha256", password.strip().encode(), salt, ITER, 32))
        # A tiny known file, so the web page (and every run) can tell at once if a password is wrong.
        if self.load("docs/data/check.enc.json", None) is None:
            self.save("docs/data/check.enc.json", {"ok": True})

    def enc(self, obj):
        iv = os.urandom(12)
        raw = gzip.compress(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode(), mtime=0)
        return {"v": 1, "iv": b64(iv), "ct": b64(self.aes.encrypt(iv, raw, None))}

    def dec(self, blob):
        try:
            raw = self.aes.decrypt(base64.b64decode(blob["iv"]), base64.b64decode(blob["ct"]), None)
        except InvalidTag:
            raise SystemExit("RADAR_PASSWORD doesn't match the password this data was saved with.")
        return json.loads(gzip.decompress(raw))

    def load(self, path, default):
        full = os.path.join(self.root, path)
        if not os.path.exists(full):
            return default
        return self.dec(json.load(open(full, encoding="utf-8")))

    def save(self, path, obj):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            json.dump(self.enc(obj), f)
