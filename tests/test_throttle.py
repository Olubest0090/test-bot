import unittest

from utils import pw_api_safe
from utils.pw_api import PWApiError
from utils.pw_api_safe import ThrottledPWApiClient, backoff_seconds


class FakeResp:
    def __init__(self, status=200, data=None, headers=None, text=""):
        self.status = status
        self._data = data
        self.headers = headers or {}
        self._text = text

    async def json(self, content_type=None):
        if self._data is None:
            raise ValueError("not json")
        return self._data

    async def text(self):
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, items):
        self.items = list(items)
        self.calls = 0

    def post(self, url, json=None):
        self.calls += 1
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make_client(items):
    session = FakeSession(items)
    client = ThrottledPWApiClient(session)
    clock = [1000.0]
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds

    client._clock = lambda: clock[0]
    client._sleep = fake_sleep
    return client, session, sleeps, clock


OK = {"data": {"ok": True}}
HTML_429 = dict(status=429, text="<html>Just a moment...</html>")


class ThrottleTests(unittest.IsolatedAsyncioTestCase):
    async def test_success(self):
        c, s, sleeps, _ = make_client([FakeResp(data=OK)])
        self.assertEqual(await c._query("k", "q"), {"ok": True})
        self.assertEqual(s.calls, 1)

    async def test_missing_key(self):
        c, _, _, _ = make_client([])
        with self.assertRaises(PWApiError):
            await c._query("", "q")

    async def test_429_then_success(self):
        c, s, sleeps, _ = make_client([FakeResp(**HTML_429), FakeResp(data=OK)])
        self.assertEqual(await c._query("k", "q"), {"ok": True})
        self.assertEqual(s.calls, 2)
        self.assertTrue(any(abs(x - 5.0) < 0.01 for x in sleeps), sleeps)  # default first backoff

    async def test_retry_after_header_is_honoured(self):
        c, s, sleeps, _ = make_client(
            [FakeResp(headers={"Retry-After": "9"}, **HTML_429), FakeResp(data=OK)]
        )
        await c._query("k", "q")
        self.assertTrue(any(abs(x - 9.0) < 0.01 for x in sleeps), sleeps)

    async def test_persistent_429_gives_up_then_fails_fast(self):
        items = [FakeResp(headers={"Retry-After": "45"}, **HTML_429)]
        c, s, sleeps, _ = make_client(items)
        with self.assertRaises(PWApiError) as cm:
            await c._query("k", "q")
        self.assertIn("rate limited", str(cm.exception))
        self.assertEqual(s.calls, 1)  # 45s pause is over the cap, so no more attempts
        # The pause is still active: the next call fails at once, without sleeping or calling the API.
        before = list(sleeps)
        with self.assertRaises(PWApiError) as cm2:
            await c._query("k", "q")
        self.assertIn("cooldown", str(cm2.exception))
        self.assertEqual(sleeps, before)
        self.assertEqual(s.calls, 1)

    async def test_all_attempts_429_raises(self):
        items = [FakeResp(**HTML_429) for _ in range(pw_api_safe.MAX_ATTEMPTS)]
        c, s, _, _ = make_client(items)
        with self.assertRaises(PWApiError):
            await c._query("k", "q")
        self.assertEqual(s.calls, pw_api_safe.MAX_ATTEMPTS)

    async def test_graphql_schema_error_message_is_preserved(self):
        err = {"errors": [{"message": 'Cannot query field "attcas1" on type "WarAttack".'}]}
        c, s, _, _ = make_client([FakeResp(data=err)])
        with self.assertRaises(PWApiError) as cm:
            await c._query("k", "q")
        self.assertIn('Cannot query field', str(cm.exception))
        self.assertEqual(s.calls, 1)  # not retried

    async def test_graphql_rate_limit_error_retries(self):
        err = {"errors": [{"message": "Rate limit exceeded"}]}
        c, s, _, _ = make_client([FakeResp(data=err), FakeResp(data=OK)])
        self.assertEqual(await c._query("k", "q"), {"ok": True})
        self.assertEqual(s.calls, 2)

    async def test_non_json_non_429_is_a_hard_error(self):
        c, s, _, _ = make_client([FakeResp(status=502, text="<html>Bad gateway</html>")])
        with self.assertRaises(PWApiError) as cm:
            await c._query("k", "q")
        self.assertIn("HTTP 502", str(cm.exception))
        self.assertEqual(s.calls, 1)

    async def test_network_error_retries_then_succeeds(self):
        c, s, _, _ = make_client([ConnectionError("boom"), FakeResp(data=OK)])
        self.assertEqual(await c._query("k", "q"), {"ok": True})
        self.assertEqual(s.calls, 2)

    async def test_network_error_every_time_raises(self):
        c, s, _, _ = make_client([ConnectionError("boom")] * pw_api_safe.MAX_ATTEMPTS)
        with self.assertRaises(PWApiError) as cm:
            await c._query("k", "q")
        self.assertIn("Could not reach", str(cm.exception))

    async def test_requests_are_spaced(self):
        c, s, sleeps, clock = make_client([FakeResp(data=OK), FakeResp(data=OK), FakeResp(data=OK)])
        start = clock[0]
        for _ in range(3):
            await c._query("k", "q")
        # three calls need two gaps of MIN_INTERVAL_SECONDS
        self.assertGreaterEqual(clock[0] - start, 2 * pw_api_safe.MIN_INTERVAL_SECONDS - 0.001)

    def test_backoff_seconds(self):
        self.assertEqual(backoff_seconds(None, 0), 5.0)
        self.assertEqual(backoff_seconds(None, 1), 10.0)
        self.assertEqual(backoff_seconds("7", 0), 7.0)
        self.assertEqual(backoff_seconds("abc", 2), 20.0)
        self.assertEqual(backoff_seconds("9999", 0), pw_api_safe.MAX_BACKOFF_SECONDS)
        self.assertEqual(backoff_seconds("0", 0), 1.0)


if __name__ == "__main__":
    unittest.main()
