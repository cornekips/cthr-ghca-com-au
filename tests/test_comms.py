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
spec = {"contacts": {"work": {"email": "W@x.com"}, "home": {"phone": "0840440404", "mobile": "0404 404 040", "email": "h@x.com"}},
        "emergencyContacts": {"primary": {"mobile": "0499 999 999", "email": "k@x.com"}}}
assert extract_contacts(spec) == {"work_email": "w@x.com", "home_email": "h@x.com", "mobile": "+61404404040"}
assert extract_contacts({"contacts": {"home": {"phone": "0840440404"}}, "workingHours": {"email": "z@z.com"}})["mobile"] is None
print("ok")
