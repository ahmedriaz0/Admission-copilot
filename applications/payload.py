"""The stored application snapshot keeps no CNIC or mobile number. The numbers live only, encrypted, on the user record.

strip() makes the copy that is stored: the two numbers are replaced by keyed hashes (HMAC with FIELD_ENCRYPTION_KEY, so they cannot be
brute-forced without the key) which are used only to notice that the numbers changed after approval. full() adds the numbers back from the
user record at the moment a response or data pack is built."""
import copy

from accounts.crypto import lookup_hash


def _h(kind, value):
    return lookup_hash(f"application-payload:{kind}:{value}")  # own prefix: never equals the hash stored on the user


def strip(full_payload):
    p = copy.deepcopy(full_payload)
    a = p["applicant"]
    p["identity_hashes"] = {"cnic": _h("cnic", a.pop("cnic")), "mobile": _h("mobile", a.pop("mobile"))}
    return p


def full(app):
    p = copy.deepcopy(app.payload)
    if p.pop("identity_hashes", None) is not None:
        user = app.profile.user
        p["applicant"]["cnic"], p["applicant"]["mobile"] = user.cnic_enc, user.mobile_enc
    return p
