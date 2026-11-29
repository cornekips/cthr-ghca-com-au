import json
import boto3
from . import config

_client = None

def _sm():
    global _client
    if _client is None:
        _client = boto3.client("secretsmanager", region_name=config.REGION)
    return _client

def get_json(secret_id):
    return json.loads(_sm().get_secret_value(SecretId=secret_id)["SecretString"])

def put_json(secret_id, value):
    _sm().put_secret_value(SecretId=secret_id, SecretString=json.dumps(value))
