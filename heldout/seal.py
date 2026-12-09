"""Commit, verify, encrypt or restore precommitted answer keys. No network access."""

import argparse
import os
import subprocess
from pathlib import Path

from .model import canonical, digest, loads, require, validate_case


def exclusive(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def sync_dir(directory):
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read(path):
    require(path.is_file() and not path.is_symlink(), 'expected a regular non-symlink file')
    return path.read_bytes()


def packets(folder):
    result = {}
    for p in sorted(folder.glob('*/case.json')):
        require(not p.parent.is_symlink(), 'symlink case folder')
        obj = loads(read(p))
        require(isinstance(obj, dict) and 'key' not in obj, 'packet contains private key or is not an object')
        cid = p.parent.name
        require(obj.get('case_id') == cid and obj.get('split') == 'confirmation', 'packet identity or split')
        result[cid] = obj
    require(result, 'no confirmation packets')
    return result


def keys(folder, cases, encrypted=False):
    suffix = '.key.enc' if encrypted else '.key.json'
    paths = {p.name[:-len(suffix)]: p for p in folder.glob('*' + suffix)}
    require(paths.keys() == cases.keys(), 'key and packet ID sets differ')
    return {cid: read(paths[cid]) for cid in sorted(paths)}


def manifest(cases, plain):
    rows = []
    for cid, packet in sorted(cases.items()):
        key = loads(plain[cid])
        validate_case({**packet, 'key': key})
        rows.append(dict(case_id=cid, packet_sha256=digest(canonical(packet)), key_sha256=digest(canonical(key))))
    return canonical({'cases': rows})


def crypt(data, secret, decrypt=False):
    # OpenSSL's passphrase reader stops at LF/NUL. Encode all 32 key bytes.
    r, w = os.pipe()
    try:
        with os.fdopen(w, 'wb') as f:
            f.write(secret.hex().encode('ascii') + b'\n')
        cmd = ['openssl', 'enc', '-aes-256-cbc', '-pbkdf2', '-iter', '100000', '-md', 'sha256',
               '-pass', f'fd:{r}', '-d' if decrypt else '-e']
        proc = subprocess.run(cmd, input=data, capture_output=True, pass_fds=(r,), check=False)
        require(proc.returncode == 0, 'OpenSSL operation failed')
        return proc.stdout
    finally:
        os.close(r)


def run(action, packet_dir, sealed, sha256=None, key_file=None):
    cases = packets(packet_dir)
    commitment = sealed / 'commitment.json'
    if action == 'commit':
        data = manifest(cases, keys(sealed, cases))
        exclusive(commitment, data)
        sync_dir(sealed)
        return digest(data)
    committed = read(commitment)
    require(digest(committed) == sha256, 'commitment digest differs from pin')
    if action in ('verify', 'encrypt'):
        plain = keys(sealed, cases)
        require(manifest(cases, plain) == committed, 'packet or plaintext differs from commitment')
        if action == 'verify':
            return sha256
    require(action in ('encrypt', 'decrypt'), 'unknown action')
    require(key_file is not None, 'key file required')
    require(not any(key_file.resolve().is_relative_to(root.resolve()) for root in (packet_dir, sealed)),
            'passphrase file must be separate from bank folders')
    secret = read(key_file)
    require(len(secret) == 32, 'passphrase file must contain exactly 32 raw bytes')
    output_ext = '.key.enc' if action == 'encrypt' else '.key.json'
    require(not list(sealed.glob('*' + output_ext)), 'would overwrite existing outputs')
    if action == 'decrypt':
        restored = {cid: crypt(data, secret, True) for cid, data in keys(sealed, cases, True).items()}
        require(manifest(cases, restored) == committed, 'restored keys differ from commitment')
        for cid, data in restored.items():
            exclusive(sealed / (cid + output_ext), canonical(loads(data)))
        sync_dir(sealed)
    else:
        for cid, data in plain.items():
            exclusive(sealed / (cid + output_ext), crypt(canonical(loads(data)), secret))
        sync_dir(sealed)
        restored = {cid: crypt(data, secret, True) for cid, data in keys(sealed, cases, True).items()}
        require(manifest(packets(packet_dir), restored) == committed, 'round-trip differs from commitment')
        require(keys(sealed, cases) == plain, 'staged plaintext changed during encryption')
        for cid in plain:
            (sealed / (cid + '.key.json')).unlink()
        sync_dir(sealed)
    return sha256


def main():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest='action', required=True)
    for name in ('commit', 'verify', 'encrypt', 'decrypt'):
        sub = commands.add_parser(name)
        sub.add_argument('packet_dir', type=Path, help='confirmation/<case_id>/case.json parent split folder')
        sub.add_argument('sealed', type=Path, help='dedicated key staging folder')
        if name != 'commit':
            sub.add_argument('--sha256', required=True, help='independently recorded commitment digest')
        if name in ('encrypt', 'decrypt'):
            sub.add_argument('--key-file', required=True, type=Path, help='separate random 32-byte raw file')
    try:
        print(run(**vars(p.parse_args())))
    except (ValueError, OSError) as e:
        p.exit(1, f'{e}\n')


if __name__ == '__main__':
    main()