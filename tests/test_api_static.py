import ast
import pathlib
import unittest

from utils import database as db
from utils.pw_api import PWApiClient, PWApiError

ROOT = pathlib.Path(__file__).resolve().parent.parent
PY_FILES = sorted(list((ROOT / "cogs").glob("*.py")) + list((ROOT / "utils").glob("*.py")) + [ROOT / "bot.py"])


class FakeClient(PWApiClient):
    """PWApiClient with a scripted transport (no network)."""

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


def nation_row(**kw):
    base = {"id": 1, "nation_name": "Nigeria", "cities": [{"id": 1, "infrastructure": 1000}],
            "offensive_wars": [], "defensive_wars": [], "last_active": "2026-12-01 09:00:00"}
    base.update(kw)
    return base


class ApiClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_name_lookup_requests_full_data(self):
        # Regression: name lookups used a slim query (no cities / wars / last_active).
        c = FakeClient([{"nations": {"data": [nation_row()]}}])
        n = await c.get_nation_by_name("k", "Nigeria")
        self.assertEqual(n["nation_name"], "Nigeria")
        q = c.queries[0]
        for field in ("cities", "offensive_wars", "defensive_wars", "last_active", "alliance_position",
                      "vacation_mode_turns", "domestic_policy"):
            self.assertIn(field, q)
        self.assertIn("nation_name: $v", q)

    async def test_id_lookup_uses_id_filter(self):
        c = FakeClient([{"nations": {"data": [nation_row()]}}])
        await c.get_nation("k", 12345)
        self.assertIn("id: $v", c.queries[0])

    async def test_schema_error_falls_back_to_core_query(self):
        err = PWApiError("[{'message': 'Cannot query field \"projects\" on type \"Nation\".'}]")
        c = FakeClient([err, {"nations": {"data": [nation_row()]}}])
        n = await c.get_nation("k", 1)
        self.assertIsNotNone(n)
        self.assertEqual(len(c.queries), 2)
        self.assertNotIn("projects", c.queries[1])
        self.assertIn("cities", c.queries[1])

    async def test_other_errors_are_not_hidden(self):
        c = FakeClient([PWApiError("Invalid API key")])
        with self.assertRaises(PWApiError):
            await c.get_nation("k", 1)
        self.assertEqual(len(c.queries), 1)

    async def test_not_found_returns_none(self):
        c = FakeClient([{"nations": {"data": []}}, PWApiError("unknown filter")])
        self.assertIsNone(await c.get_nation_by_name("k", "Nope"))

    async def test_active_wars_parse_dedupe_and_sides(self):
        w1 = {"id": 1, "turns_left": 50, "attacker": {"id": 9}, "defender": {"id": 100}}
        w2 = {"id": 2, "turns_left": 0, "attacker": {"id": 9}, "defender": {"id": 100}}   # expired
        w3 = {"id": 3, "turns_left": 40, "attacker": {"id": 101}, "defender": {"id": 100}}  # internal
        data = {"alliances": {"data": [{"id": 5, "nations": [
            {"id": 100, "alliance_position": "MEMBER", "offensive_wars": [], "defensive_wars": [w1, w2, w3]},
            {"id": 101, "alliance_position": "OFFICER", "offensive_wars": [w3], "defensive_wars": []},
        ]}]}}
        c = FakeClient([data])
        wars = await c.get_active_wars("k", 5)
        got = sorted((w["id"], w["_side"]) for w in wars)
        self.assertEqual(got, [(1, "defense"), (3, "defense"), (3, "offense")])
        offense = [w for w in wars if w["_side"] == "offense"][0]
        self.assertEqual(offense["_our_position"], "OFFICER")

    async def test_empty_alliance_is_an_error_not_no_wars(self):
        c = FakeClient([{"alliances": {"data": []}}])
        with self.assertRaises(PWApiError):
            await c.get_active_wars("k", 5)

    async def test_members_full_is_cached_and_fresh_bypasses(self):
        data = {"alliances": {"data": [{"id": 5, "nations": [{"id": 1}]}]}}
        c = FakeClient([data, data])
        await c.get_alliance_members_full("k", 5)
        await c.get_alliance_members_full("k", 5)
        self.assertEqual(len(c.queries), 1)
        await c.get_alliance_members_full("k", 5, fresh=True)
        self.assertEqual(len(c.queries), 2)


# ----------------------------------------------------------------------------
# Static checks (stand-in for cog loading, which needs discord.py)
# ----------------------------------------------------------------------------

def parse(path):
    return ast.parse(path.read_text(), filename=str(path))


def top_level_names(path):
    names = set()
    for node in parse(path).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                names.add((a.asname or a.name).split(".")[0])
    return names


class StaticChecks(unittest.TestCase):
    def test_all_files_compile(self):
        for p in PY_FILES:
            compile(p.read_text(), str(p), "exec")

    def test_database_references_exist(self):
        missing = []
        for p in PY_FILES:
            for node in ast.walk(parse(p)):
                if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                        and node.value.id in ("database", "db") and p.name != "database.py"):
                    if not hasattr(db, node.attr):
                        missing.append(f"{p.name}: database.{node.attr}")
        self.assertEqual(missing, [])

    def test_pw_client_methods_exist(self):
        missing = []
        for p in PY_FILES:
            for node in ast.walk(parse(p)):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute) \
                        and node.value.attr == "pw_client":
                    if not hasattr(PWApiClient, node.attr):
                        missing.append(f"{p.name}: pw_client.{node.attr}")
        self.assertEqual(missing, [])

    def test_internal_imports_resolve(self):
        problems = []
        for p in PY_FILES:
            for node in ast.walk(parse(p)):
                if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("utils."):
                    target = ROOT / (node.module.replace(".", "/") + ".py")
                    if not target.exists():
                        problems.append(f"{p.name}: no module {node.module}")
                        continue
                    names = top_level_names(target)
                    for a in node.names:
                        if a.name != "*" and a.name not in names:
                            problems.append(f"{p.name}: {node.module}.{a.name} not defined")
                if isinstance(node, ast.ImportFrom) and node.module is None:
                    # "from utils import database, embeds"
                    pass
        self.assertEqual(problems, [])

    def test_from_utils_import_modules_exist(self):
        for p in PY_FILES:
            for node in ast.walk(parse(p)):
                if isinstance(node, ast.ImportFrom) and node.module == "utils":
                    for a in node.names:
                        self.assertTrue((ROOT / "utils" / f"{a.name}.py").exists(), f"{p.name}: utils.{a.name}")

    def test_every_cog_has_setup_and_bot_loads_them(self):
        bot_src = (ROOT / "bot.py").read_text()
        for p in (ROOT / "cogs").glob("*.py"):
            if p.name == "__init__.py":
                continue
            self.assertIn("setup", top_level_names(p), p.name)
            self.assertIn(f'"cogs.{p.stem}"', bot_src, f"{p.stem} not in INITIAL_COGS")

    def test_slash_command_rules(self):
        """Things discord.py rejects at load/sync time: duplicate names, bad describe() names, long text."""
        expected = {
            ("", "link"), ("", "unlink"), ("", "whois"), ("", "who"), ("", "advise"), ("", "counter"), ("stats_war", "warscost"), ("stats_war", "warcostranking"), ("", "backfill"),
            ("", "sponsor"),
            ("setup", "alliance"), ("setup", "apikey"), ("setup", "role"), ("setup", "status"), ("setup", "check"),
            ("alerts", "channel"), ("alerts", "list"), ("alerts", "refresh"),
            ("warroom", "create"), ("warroom", "close"), ("warroom", "auto"), ("warroom", "list"), ("warroom", "sync"),
            ("find", "enemy"),
        }
        found, problems = [], []
        for p in (ROOT / "cogs").glob("*.py"):
            tree = parse(p)
            groups = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) \
                        and getattr(node.value.func, "attr", "") == "Group":
                    for kw in node.value.keywords:
                        if kw.arg == "name":
                            groups[node.targets[0].id] = kw.value.value
            for fn in ast.walk(tree):
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                argnames = {a.arg for a in fn.args.args + fn.args.kwonlyargs}
                for dec in fn.decorator_list:
                    if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                        continue
                    attr = dec.func.attr
                    if attr == "command":
                        owner = dec.func.value.id if isinstance(dec.func.value, ast.Name) else ""
                        group = groups.get(owner, "")
                        name = next(kw.value.value for kw in dec.keywords if kw.arg == "name")
                        desc = next((kw.value.value for kw in dec.keywords if kw.arg == "description"), "")
                        found.append((group, name))
                        if not 1 <= len(desc) <= 100:
                            problems.append(f"{p.name}:{name} description length {len(desc)}")
                    if attr in ("describe", "choices"):
                        for kw in dec.keywords:
                            if kw.arg not in argnames:
                                problems.append(f"{p.name}:{fn.name} @{attr} names unknown parameter {kw.arg}")
                            if attr == "describe" and isinstance(kw.value, ast.Constant) and len(kw.value.value) > 100:
                                problems.append(f"{p.name}:{fn.name}.{kw.arg} describe too long")
        self.assertEqual(problems, [])
        self.assertEqual(len(found), len(set(found)), f"duplicate command names: {found}")
        self.assertEqual(set(found), expected)


if __name__ == "__main__":
    unittest.main()
