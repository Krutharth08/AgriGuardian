"""Q7: verified Supabase sessions are cached briefly, and the users row is rewritten only when needed."""
import base64
import json
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import httpx
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from backend.app.core import auth


def _b64(value: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()


def jwt_with(**claims) -> str:
    """A JWT-shaped string; its signature is never checked locally (Supabase, mocked here, verifies it)."""
    return f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64(claims)}.signature"


def provider_ok(user_id, email="farmer@example.test"):
    response = mock.Mock(status_code=200)
    response.json.return_value = {"id": str(user_id), "email": email, "phone": None,
                                  "user_metadata": {"full_name": "Field Farmer"}}
    return response


def existing_user(user_id, *, email="farmer@example.test", updated_minutes_ago=5):
    return SimpleNamespace(id=user_id, email=email, phone=None, name="Field Farmer", profile_photo_url=None,
                           updated_at=datetime.now(timezone.utc) - timedelta(minutes=updated_minutes_ago))


class TokenCacheTests(unittest.TestCase):
    def setUp(self):
        auth.reset_token_cache()
        self.addCleanup(auth.reset_token_cache)
        for name, value in (("supabase_url", "https://auth.example.test"), ("supabase_anon_key", "public-anon-key")):
            patcher = mock.patch.object(auth.settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.user_id = uuid4()

    def call(self, token, db=None):
        db = db or mock.Mock(get=mock.Mock(return_value=existing_user(self.user_id)))
        return auth.get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token), db)

    def test_same_token_twice_calls_supabase_once(self):
        token = jwt_with(sub=str(self.user_id), exp=int(time.time()) + 3600)
        with mock.patch.object(auth.httpx, "get", return_value=provider_ok(self.user_id)) as provider:
            first = self.call(token)
            second = self.call(token)
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(second.id, self.user_id)

    def test_different_tokens_are_verified_separately(self):
        with mock.patch.object(auth.httpx, "get", return_value=provider_ok(self.user_id)) as provider:
            self.call(jwt_with(exp=int(time.time()) + 3600, n=1))
            self.call(jwt_with(exp=int(time.time()) + 3600, n=2))
        self.assertEqual(provider.call_count, 2)

    def test_cache_entry_expires_after_at_most_60_seconds(self):
        token = jwt_with(exp=int(time.time()) + 3600)
        clock = [1000.0]
        with mock.patch.object(auth.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(auth.httpx, "get", return_value=provider_ok(self.user_id)) as provider:
            self.call(token)
            clock[0] += 59
            self.call(token)
            self.assertEqual(provider.call_count, 1)
            clock[0] += 2  # 61 s after verification
            self.call(token)
        self.assertEqual(provider.call_count, 2)

    def test_ttl_never_outlives_token_exp(self):
        self.assertAlmostEqual(auth._cache_ttl(jwt_with(exp=time.time() + 10)), 10, delta=1)
        self.assertEqual(auth._cache_ttl(jwt_with(exp=time.time() + 3600)), auth.TOKEN_CACHE_TTL_SECONDS)
        self.assertEqual(auth.TOKEN_CACHE_TTL_SECONDS, 60)
        # No readable exp: the 60 s cap applies.
        for token in ("opaque-token", jwt_with(sub="x"), jwt_with(exp="soon"), "a.!!!.c"):
            self.assertEqual(auth._cache_ttl(token), 60, token)
        token = jwt_with(exp=int(time.time()) + 5)
        clock = [1000.0]
        with mock.patch.object(auth.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(auth.httpx, "get", return_value=provider_ok(self.user_id)) as provider:
            self.call(token)
            clock[0] += 7  # past the token's own expiry, well inside 60 s
            self.call(token)
        self.assertEqual(provider.call_count, 2)

    def test_expired_token_is_401_without_cache_or_provider_call(self):
        with mock.patch.object(auth.httpx, "get") as provider, self.assertRaises(HTTPException) as raised:
            self.call(jwt_with(exp=int(time.time()) - 5))
        self.assertEqual(raised.exception.status_code, 401)
        provider.assert_not_called()
        self.assertEqual(len(auth._token_cache), 0)

    def test_rejected_token_is_401_and_not_cached(self):
        token = jwt_with(exp=int(time.time()) + 3600)
        with mock.patch.object(auth.httpx, "get", return_value=mock.Mock(status_code=401)) as provider:
            for _ in range(2):
                with self.assertRaises(HTTPException) as raised:
                    self.call(token)
                self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(len(auth._token_cache), 0)

    def test_provider_outage_without_cache_entry_is_503(self):
        token = jwt_with(exp=int(time.time()) + 3600)
        failures = (httpx.ConnectError("down"), httpx.ReadTimeout("slow"), mock.Mock(status_code=500),
                    mock.Mock(status_code=503), mock.Mock(status_code=429))
        for failure in failures:
            kwargs = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
            with self.subTest(failure=failure), mock.patch.object(auth.httpx, "get", **kwargs):
                with self.assertRaises(HTTPException) as raised:
                    self.call(token)
                self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(len(auth._token_cache), 0)

    def test_cached_session_survives_short_provider_outage(self):
        token = jwt_with(exp=int(time.time()) + 3600)
        with mock.patch.object(auth.httpx, "get", return_value=provider_ok(self.user_id)):
            self.call(token)
        with mock.patch.object(auth.httpx, "get", side_effect=httpx.ConnectError("down")) as provider:
            self.assertEqual(self.call(token).id, self.user_id)
        provider.assert_not_called()

    def test_cache_stores_only_token_digest(self):
        token = jwt_with(exp=int(time.time()) + 3600, secret_marker="do-not-store")
        with mock.patch.object(auth.httpx, "get", return_value=provider_ok(self.user_id)):
            self.call(token)
        keys = list(auth._token_cache._entries)
        self.assertEqual(len(keys), 1)
        self.assertEqual(len(keys[0]), 64)
        self.assertNotIn(token, repr(auth._token_cache._entries))

    def test_cache_is_bounded_and_evicts_oldest(self):
        cache = auth._TokenCache(max_entries=3)
        for index in range(4):
            cache.put(f"k{index}", {"id": index}, 60)
        self.assertEqual(len(cache), 3)
        self.assertIsNone(cache.get("k0"))
        self.assertEqual(cache.get("k3"), {"id": 3})
        self.assertEqual(auth.TOKEN_CACHE_MAX_ENTRIES, 1000)

    def test_cache_is_thread_safe(self):
        cache = auth._TokenCache(max_entries=50)
        errors = []

        def work(offset):
            try:
                for index in range(500):
                    cache.put(f"{offset}-{index}", {"i": index}, 60)
                    cache.get(f"{offset}-{index - 1}")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(cache), 50)


class ProfileWriteTests(unittest.TestCase):
    def setUp(self):
        auth.reset_token_cache()
        self.addCleanup(auth.reset_token_cache)
        self.user_id = uuid4()
        self.now = datetime.now(timezone.utc)

    def refresh(self, user, **values):
        db = mock.Mock()
        fields = {"email": user.email, "phone": user.phone, "name": None, "photo": None}
        fields.update(values)
        auth._refresh_user(db, user, fields["email"], fields["phone"], fields["name"], fields["photo"], self.now)
        return db

    def test_unchanged_recent_profile_is_not_written(self):
        user = existing_user(self.user_id, updated_minutes_ago=5)
        before = user.updated_at
        db = self.refresh(user)
        db.commit.assert_not_called()
        self.assertEqual(user.updated_at, before)

    def test_changed_fields_are_written(self):
        for change in ({"email": "new@example.test"}, {"phone": "+911234567890"}, {"photo": "https://example.test/p.png"}):
            with self.subTest(change=change):
                user = existing_user(self.user_id)
                db = self.refresh(user, **change)
                db.commit.assert_called_once()
                self.assertEqual(user.updated_at, self.now)
        user = existing_user(self.user_id)
        user.name = None
        db = self.refresh(user, name="Field Farmer")
        db.commit.assert_called_once()
        self.assertEqual(user.name, "Field Farmer")

    def test_profile_older_than_an_hour_is_touched(self):
        for row in (existing_user(self.user_id, updated_minutes_ago=61), SimpleNamespace(**{**vars(existing_user(self.user_id)), "updated_at": None})):
            db = self.refresh(row)
            db.commit.assert_called_once()
            self.assertEqual(row.updated_at, self.now)
        naive = existing_user(self.user_id, updated_minutes_ago=5)
        naive.updated_at = naive.updated_at.replace(tzinfo=None)
        self.refresh(naive).commit.assert_not_called()

    def test_repeated_requests_do_not_write_users_row(self):
        user = existing_user(self.user_id)
        db = mock.Mock(get=mock.Mock(return_value=user))
        token = jwt_with(exp=int(time.time()) + 3600)
        with mock.patch.object(auth.settings, "supabase_url", "https://auth.example.test"), \
             mock.patch.object(auth.settings, "supabase_anon_key", "anon"), \
             mock.patch.object(auth.httpx, "get", return_value=provider_ok(self.user_id)):
            for _ in range(3):
                auth.get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token), db)
        db.commit.assert_not_called()
        db.add.assert_not_called()


if __name__ == "__main__":
    unittest.main()
