from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection
from django.test import TestCase

from .crypto import decrypt, encrypt, lookup_hash
from .models import User


class CnicStorageTests(TestCase):
    def test_roundtrip_and_not_plaintext_in_db(self):
        u = User(username="s1")
        u.set_cnic("35202-1234567-1")
        u.save()
        with connection.cursor() as c:
            c.execute("select cnic_enc from accounts_user where id=%s", [u.id])
            raw = c.fetchone()[0]
        self.assertNotIn("3520212345671", raw)
        self.assertEqual(User.objects.get(pk=u.pk).cnic_enc, "3520212345671")
        self.assertEqual(User.objects.get(cnic_hash=lookup_hash("3520212345671")).pk, u.pk)

    def test_duplicate_cnic_rejected(self):
        for name in ("a", "b"):
            u = User(username=name)
            u.set_cnic("3520212345671")
            if name == "a":
                u.save()
        with self.assertRaises(IntegrityError):
            u.save()

    def test_bad_cnic_rejected(self):
        with self.assertRaises(ValidationError):
            User(username="x").set_cnic("123")

    def test_encrypt_is_randomised(self):
        self.assertNotEqual(encrypt("x"), encrypt("x"))
        self.assertEqual(decrypt(encrypt("x")), "x")
