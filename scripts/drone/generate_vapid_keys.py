"""Print a new VAPID key pair for Web Push to stdout. Never writes files.

Usage:  python scripts/drone/generate_vapid_keys.py
Copy the values into the server's environment (not into code or a committed file):
    VAPID_PUBLIC_KEY=...   VAPID_PRIVATE_KEY=...   VAPID_SUBJECT=mailto:you@example.org
"""
import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def main() -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    private_value = key.private_numbers().private_value.to_bytes(32, "big")
    public_point = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    print(f"VAPID_PUBLIC_KEY={b64url(public_point)}")
    print(f"VAPID_PRIVATE_KEY={b64url(private_value)}")
    print("VAPID_SUBJECT=mailto:replace-with-your-contact@example.org")


if __name__ == "__main__":
    main()
