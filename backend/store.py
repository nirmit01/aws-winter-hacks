"""Tiny storage layer.

* In AWS (TABLE_NAME is set) -> DynamoDB single table with keys pk / sk.
* Locally (no TABLE_NAME)    -> in-memory dict, so you can run everything with no AWS account.
"""
import json
import os
import threading
from decimal import Decimal


def _to_ddb(o):
    if isinstance(o, float):
        return Decimal(str(o))
    if isinstance(o, dict):
        return {k: _to_ddb(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_to_ddb(v) for v in o]
    return o


def _from_ddb(o):
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else float(o)
    if isinstance(o, dict):
        return {k: _from_ddb(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_from_ddb(v) for v in o]
    return o


class DynamoStore:
    def __init__(self, table_name):
        import boto3

        self.table = boto3.resource("dynamodb").Table(table_name)

    def put(self, item):
        self.table.put_item(Item=_to_ddb(item))

    def get(self, pk, sk):
        r = self.table.get_item(Key={"pk": pk, "sk": sk})
        return _from_ddb(r["Item"]) if "Item" in r else None

    def query(self, pk):
        from boto3.dynamodb.conditions import Key

        items = []
        kwargs = {"KeyConditionExpression": Key("pk").eq(pk)}
        while True:
            r = self.table.query(**kwargs)
            items += r["Items"]
            if "LastEvaluatedKey" not in r:
                break
            kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        return [_from_ddb(i) for i in items]

    def delete(self, pk, sk):
        self.table.delete_item(Key={"pk": pk, "sk": sk})


class MemoryStore:
    """Same interface as DynamoStore. Items are JSON round-tripped so callers
    get copies (like a real database) and cannot mutate stored state by accident."""

    def __init__(self):
        self._d = {}
        self._lock = threading.RLock()

    def put(self, item):
        with self._lock:
            self._d[(item["pk"], item["sk"])] = json.dumps(item)

    def get(self, pk, sk):
        with self._lock:
            v = self._d.get((pk, sk))
            return json.loads(v) if v else None

    def query(self, pk):
        with self._lock:
            return [json.loads(v) for (p, _), v in sorted(self._d.items()) if p == pk]

    def delete(self, pk, sk):
        with self._lock:
            self._d.pop((pk, sk), None)


_store = None


def get_store():
    global _store
    if _store is None:
        table = os.environ.get("TABLE_NAME")
        _store = DynamoStore(table) if table else MemoryStore()
    return _store
