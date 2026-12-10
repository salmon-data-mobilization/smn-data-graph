import os
import subprocess
import tempfile
import unittest
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from heldout import seal
from heldout.model import Invalid, canonical, digest, loads
from heldout.tests.fixtures import example


class Seal(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        root = Path(t.name)
        self.pack = root/'packets'; self.pack.mkdir()
        self.stage = root/'staging'; self.stage.mkdir()
        self.secret = root/'secret'; self.secret.write_bytes(bytes(range(32)))  # includes NUL and LF
        self.original = {}
        for cid in ['z','a']:
            c,_ = example(cid); c['split'] = 'confirmation'; key = c.pop('key')
            (self.pack/cid).mkdir(); (self.pack/cid/'case.json').write_bytes(canonical(c))
            self.original[cid] = canonical(key)
            (self.stage/(cid+'.key.json')).write_bytes(self.original[cid]+b'\n')
        self.pin = self.run_action('commit')

    def run_action(self, name, pin=None, secret=None):
        return seal.run(name,self.pack,self.stage,pin,secret)

    def test_roundtrip(self):
        data = (self.stage/'commitment.json').read_bytes()
        self.assertEqual(self.pin,digest(data)); entries = loads(data)['cases']
        self.assertEqual([e['case_id'] for e in entries],['a','z'])
        for e in entries:
            cid = e['case_id']; self.assertEqual(e['packet_sha256'],digest((self.pack/cid/'case.json').read_bytes()))
            self.assertEqual(e['key_sha256'],digest(self.original[cid]))
        self.assertEqual(self.run_action('verify',self.pin),self.pin)
        with self.assertRaises(FileExistsError): self.run_action('commit')
        self.run_action('encrypt', self.pin,self.secret)
        self.assertFalse(list(self.stage.glob('*.key.json')))
        self.assertEqual((self.stage/'a.key.enc').stat().st_mode & 0o777,0o600)
        self.assertNotEqual((self.stage/'a.key.enc').read_bytes(),(self.stage/'z.key.enc').read_bytes())
        self.run_action('decrypt',self.pin,self.secret)
        for cid,k in self.original.items(): self.assertEqual((self.stage/(cid+'.key.json')).read_bytes(),k)
        with self.assertRaises(Invalid): self.run_action('decrypt',self.pin,self.secret)
        with self.assertRaises(Invalid): self.run_action('encrypt',self.pin,self.secret)

    def test_wrong_pin_or_key_or_set(self):
        for cmd in ('verify','encrypt','decrypt'):
            with self.assertRaises(Invalid): self.run_action(cmd,'0'*64,self.secret)
        with self.assertRaises(Invalid): self.run_action('encrypt', self.pin,None)
        self.secret.write_bytes(b'bad')
        with self.assertRaises(Invalid): self.run_action('encrypt', self.pin,self.secret)
        (self.stage/'extra.key.json').write_bytes(b'{}')
        with self.assertRaises(Invalid): self.run_action('verify',self.pin)

    def test_packet_or_key_drift(self):
        for path in [self.pack/'a/case.json', self.stage/'z.key.json']:
            before = path.read_bytes(); obj = loads(before)
            if 'request' in obj: obj['request']['text'] += ' changed'
            else: obj['provenance']['dissent'] = ['changed']
            path.write_bytes(canonical(obj))
            with self.assertRaises(Invalid): self.run_action('verify',self.pin)
            with self.assertRaises(Invalid): self.run_action('encrypt',self.pin,self.secret)
            path.write_bytes(before)

    def test_swapped_ciphertext(self):
        self.run_action('encrypt', self.pin, self.secret)
        wrong = loads(self.original['a']); wrong['provenance']['dissent'] = ['another invented key']
        (self.stage/'a.key.enc').write_bytes(seal.crypt(canonical(wrong), self.secret.read_bytes()))
        with self.assertRaisesRegex(Invalid, 'restored keys differ'): self.run_action('decrypt', self.pin, self.secret)
        self.assertFalse(list(self.stage.glob('*.key.json')))

    def test_private_packet(self):
        path = self.pack/'a/case.json'; packet = loads(path.read_bytes()); packet['key'] = loads(self.original['a'])
        path.write_bytes(canonical(packet))
        with self.assertRaises(Invalid): seal.packets(self.pack)

    def test_known_ciphertext(self):
        # Fixed, invented vector from an independent enc invocation; not a round trip.
        ciphertext = bytes.fromhex('53616c7465645f5f3a7927680802f7a0cd81ace7b40966ad408032c48785de19'
                                   'f320e2482d8aa4a03ae2e3e05af54bdd4ffb0cccdccb1881d3e7a4f582bae66f')
        try:
            plain = seal.crypt(ciphertext, bytes(range(32)), decrypt=True)
        except Invalid as exc:
            self.fail(f'cannot open fixed ciphertext: {exc}')
        self.assertEqual(plain, b'invented held-out ciphertext fixture')

    def test_verify_cli(self):
        with patch.object(sys, 'argv', ['seal','verify',str(self.pack),str(self.stage),'--sha256',self.pin]), redirect_stdout(StringIO()) as out:
            seal.main()
        self.assertEqual(out.getvalue().strip(), self.pin)

    def test_runbook_recovery(self):
        root = self.secret.parent; plaintext = b'invented manual recovery'
        (root/'SECRET_FILE').write_bytes(self.secret.read_bytes())
        (root/'CIPHERTEXT').write_bytes(seal.crypt(plaintext,self.secret.read_bytes()))
        doc = Path(__file__).resolve().parents[2]/'docs/heldout.md'
        command, = [line for line in doc.read_text(encoding='utf-8').splitlines() if line.startswith('(umask ')]
        result = subprocess.run(['sh','-c',command],cwd=root,capture_output=True)
        self.assertEqual(result.returncode,0); output = root/'NEW_PLAINTEXT'
        self.assertEqual(output.read_bytes(),plaintext); self.assertEqual(output.stat().st_mode & 0o777, 0o600)

    def test_failed_roundtrip_retains_every_plaintext(self):
        real = seal.crypt
        def corrupt(data,secret,decrypt=False):
            raw = real(data,secret,decrypt)
            if decrypt:
                k = loads(raw); k['slots'][0]['expected'] += 12
                return canonical(k)
            return raw
        with patch.object(seal,'crypt',side_effect=corrupt), self.assertRaises(Invalid):
            self.run_action('encrypt',self.pin,self.secret)
        self.assertEqual(len(list(self.stage.glob('*.key.json'))),2)

    def test_failed_decrypt_exposes_no_key(self):
        self.run_action('encrypt',self.pin,self.secret)
        self.secret.write_bytes(os.urandom(32))
        with self.assertRaises((ValueError,UnicodeError)): self.run_action('decrypt',self.pin,self.secret)
        self.assertFalse(list(self.stage.glob('*.key.json')))