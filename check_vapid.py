import os, base64, sys
from dotenv import load_dotenv
load_dotenv()
pub = os.getenv("VAPID_PUBLIC") or os.getenv("VAPID_PUBLIC_KEY") or ""
prv = os.getenv("VAPID_PRIVATE") or os.getenv("VAPID_PRIVATE_KEY") or ""
print("public  repr :", repr(pub[:12] + "…" + pub[-6:]), "len", len(pub))
if pub != pub.strip() or pub[:1] in "'\"" or pub[-1:] in "'\"":
    print("❌ public key has whitespace/quotes around it -> strip them in .env")
raw = base64.urlsafe_b64decode(pub.strip().strip("'\"") + "=" * (-len(pub.strip()) % 4))
print("decoded bytes:", len(raw), "first byte:", hex(raw[0]) if raw else None)
print("✅ shape ok (65 bytes, 0x04)" if len(raw) == 65 and raw[0] == 4 else "❌ not an uncompressed P-256 public key (need 65 bytes starting 0x04)")
try:
    from py_vapid import Vapid
    from cryptography.hazmat.primitives import serialization as s
    v = Vapid.from_string(prv.strip().strip("'\""))
    derived = base64.urlsafe_b64encode(v.public_key.public_bytes(s.Encoding.X962, s.PublicFormat.UncompressedPoint)).rstrip(b"=").decode()
    print("✅ private key matches public key" if derived == pub.strip().strip("'\"").rstrip("=") else f"❌ MISMATCH: private key derives {derived[:12]}…")
except Exception as e:
    print("could not check private/public match:", e)
