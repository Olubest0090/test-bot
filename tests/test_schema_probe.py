import unittest

from tests.test_warattacks import reset
from utils import pw_schema
from utils.pw_api import PWApiClient, PWApiError

TYPE_INFO = {"fields": [
    {"name": "id", "type": {"kind": "NON_NULL", "name": None, "ofType": {"kind": "SCALAR", "name": "ID", "ofType": None}}},
    {"name": "attcas1", "type": {"kind": "SCALAR", "name": "Int", "ofType": None}},
    {"name": "type", "type": {"kind": "ENUM", "name": "AttackType", "ofType": None}},
    {"name": "attacker", "type": {"kind": "OBJECT", "name": "Nation", "ofType": None}},
    {"name": "war", "type": {"kind": "NON_NULL", "name": None, "ofType": {"kind": "OBJECT", "name": "War", "ofType": None}}},
    {"name": "tags", "type": {"kind": "NON_NULL", "name": None, "ofType": {"kind": "LIST", "name": None,
                                                                          "ofType": {"kind": "SCALAR", "name": "String"}}}},
    {"name": "att_aircraft_lost", "type": {"kind": "SCALAR", "name": "Int", "ofType": None}},
]}


class FakeClient(PWApiClient):
    def __init__(self, script):
        super().__init__(session=None)
        self.script = list(script)
        self.queries = []

    async def _query(self, api_key, query, variables=None):
        self.queries.append(query)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class SchemaProbeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        reset()

    tearDown = setUp

    def test_scalar_fields_keeps_values_and_skips_objects_and_lists(self):
        self.assertEqual(pw_schema.scalar_fields(TYPE_INFO), ["id", "attcas1", "type", "att_aircraft_lost"])

    def test_scalar_fields_handles_missing_data(self):
        self.assertEqual(pw_schema.scalar_fields(None), [])
        self.assertEqual(pw_schema.scalar_fields({}), [])

    async def test_fetch_fields(self):
        c = FakeClient([{"__type": TYPE_INFO}])
        self.assertIn("att_aircraft_lost", await pw_schema.fetch_warattack_fields(c, "k"))
        self.assertIn('__type(name: "WarAttack")', c.queries[0])

    async def test_introspection_off_is_a_clear_error(self):
        with self.assertRaises(PWApiError):
            await pw_schema.fetch_warattack_fields(FakeClient([{"__type": None}]), "k")

    async def test_sample_asks_for_the_given_fields(self):
        c = FakeClient([{"warattacks": {"data": [{"id": 1, "attcas1": 0}]}}])
        rows = await pw_schema.fetch_attack_sample(c, "k", 192486, ["id", "attcas1"])
        self.assertEqual(rows, [{"id": 1, "attcas1": 0}])
        self.assertIn("war_id: [192486]", c.queries[0])
        self.assertIn("data { id attcas1 }", c.queries[0])

    async def test_sample_retries_without_order_by(self):
        err = PWApiError("[{'message': 'Unknown argument \"orderBy\" on field \"Query.warattacks\".'}]")
        c = FakeClient([err, {"warattacks": {"data": [{"id": 2}]}}])
        rows = await pw_schema.fetch_attack_sample(c, "k", 1, ["id"])
        self.assertEqual(rows, [{"id": 2}])
        self.assertIn("orderBy", c.queries[0])
        self.assertNotIn("orderBy", c.queries[1])

    async def test_sample_other_errors_propagate(self):
        with self.assertRaises(PWApiError):
            await pw_schema.fetch_attack_sample(FakeClient([PWApiError("boom")]), "k", 1, ["id"])


if __name__ == "__main__":
    unittest.main()
