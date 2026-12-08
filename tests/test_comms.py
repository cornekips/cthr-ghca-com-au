"""Run: python3 tests/test_comms.py  (no database or network needed)"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from cthrsync.comms import extract_contacts, normalise_mobile

assert normalise_mobile("0412 345 678") == "+61412345678"
assert normalise_mobile("+61 412 345 678") == "+61412345678"
assert normalise_mobile("(02) 9876 5432") is None          # landline: no SMS
p = {"workEmail": "A@Work.com.au", "personalEmail": "a@home.com",
     "personalContact": {"mobile": "0412345678", "phone": "0298765432"},
     "emergencyContacts": [{"email": "kin@x.com", "mobile": "0499999999"}]}
c = extract_contacts(p)
assert c == {"work_email": "a@work.com.au", "home_email": "a@home.com", "mobile": "+61412345678"}, c
assert extract_contacts({"email": "x@y.com"})["work_email"] == "x@y.com"   # unlabelled email counts as work
print("ok")
