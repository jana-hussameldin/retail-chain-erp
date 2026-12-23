"""Sign a release of the attendance agent so the branch PCs will install it.

    python sign_release.py --init KEYFILE # once: make the release key, write its public half
                                             # into agent.py (UPDATE_PUBLIC_KEY)
    python sign_release.py KEYFILE # each release, after raising AGENT_VERSION

A release is agent.py as it is in this folder, copied into the ar_attendance module with its
signature beside it (data/attendance_agent/agent.py and agent.py.sig). The server offers that copy
to every branch agent older than it (/retail/attendance/agent/v1/update); an agent installs it
only when the signature verifies against the public key it already carries. The private key stays
on the machine that signs -- never in the repository, never on the server.
"""
from __future__ import annotations

import argparse
import base64
import re
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HERE = Path(__file__).resolve().parent
AGENT = HERE / 'agent.py'
RELEASE = HERE.parents[1] / 'addons' / 'ar_attendance' / 'data' / 'attendance_agent'
PLACEHOLDER = re.compile(r"^UPDATE_PUBLIC_KEY = '[^']*'$", re.M)


def public_b64(private_key):
    raw = private_key.public_key().public_bytes(serialization.Encoding.Raw,
                                                serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode('ascii')


def init(keyfile: Path):
    if keyfile.exists():
        sys.exit(f"{keyfile} exists: refusing to replace a release key")
    key = Ed25519PrivateKey.generate()
    keyfile.parent.mkdir(parents=True, exist_ok=True)
    keyfile.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                          serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    source = AGENT.read_text(encoding='utf-8')
    source, count = PLACEHOLDER.subn(f"UPDATE_PUBLIC_KEY = '{public_b64(key)}'", source)
    if count != 1:
        sys.exit("UPDATE_PUBLIC_KEY not found once in agent.py")
    AGENT.write_bytes(source.encode('utf-8'))
    print(f"release key written to {keyfile}; its public half is now in agent.py")


def sign(keyfile: Path):
    key = serialization.load_pem_private_key(keyfile.read_bytes(), password=None)
    data = AGENT.read_bytes()
    if f"UPDATE_PUBLIC_KEY = '{public_b64(key)}'".encode() not in data:
        sys.exit("agent.py carries another public key than this release key's")
    version = re.search(rb"^AGENT_VERSION = '([0-9.]+)'$", data, re.M)
    if not version:
        sys.exit("AGENT_VERSION not found in agent.py")
    RELEASE.mkdir(parents=True, exist_ok=True)
    (RELEASE / 'agent.py').write_bytes(data)
    (RELEASE / 'agent.py.sig').write_text(base64.b64encode(key.sign(data)).decode('ascii') + '\n',
                                          encoding='ascii')
    print(f"agent {version.group(1).decode()} signed into {RELEASE}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('keyfile', type=Path)
    parser.add_argument('--init', action='store_true')
    args = parser.parse_args()
    (init if args.init else sign)(args.keyfile)


if __name__ == '__main__':
    main()
