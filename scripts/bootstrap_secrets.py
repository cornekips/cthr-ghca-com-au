"""Create/update the three Secrets Manager secrets. Run from CloudShell or your laptop (AWS CLI/boto3 with
admin rights), NOT on the Plesk host. Values are typed at a hidden prompt; nothing is echoed or written to disk.
    python scripts/bootstrap_secrets.py
"""
import getpass
import json
import boto3

REGION = "ap-southeast-2"
sm = boto3.client("secretsmanager", region_name=REGION)

def put(name, value, desc):
    s = json.dumps(value)
    try:
        sm.create_secret(Name=name, SecretString=s, Description=desc)
        print("created", name)
    except sm.exceptions.ResourceExistsException:
        sm.put_secret_value(SecretId=name, SecretString=s)
        print("updated", name)

put("cthr/enablehr/oauth",
    {"client_id": input("enableHR client id [ghca]: ") or "ghca",
     "client_secret": getpass.getpass("enableHR client secret (hidden): ")},
    "enableHR OAuth2 client for cthr.ghca.com.au HR sync")
put("cthr/db/credentials",
    {"host": input("RDS endpoint (as in Plesk): "), "port": 5432, "dbname": "ctrhr_db", "user": "ctrhr_user",
     "password": getpass.getpass("ctrhr_user password (hidden): ")},
    "Database credentials for ctrhr_db")
# Tokens secret is written by `python -m cthrsync authorize`; create an empty shell so IAM can be scoped to it.
try:
    sm.create_secret(Name="cthr/enablehr/tokens", SecretString="{}", Description="Rotating enableHR refresh token")
    print("created cthr/enablehr/tokens")
except sm.exceptions.ResourceExistsException:
    print("cthr/enablehr/tokens already exists")
