import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from backend.app.core.auth import get_current_user, reset_token_cache


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        reset_token_cache()
        self.addCleanup(reset_token_cache)

    def test_missing_bearer_token_is_rejected(self):
        with self.assertRaises(HTTPException) as raised:
            get_current_user(credentials=None, db=Mock())
        self.assertEqual(raised.exception.status_code, 401)

    def test_missing_supabase_configuration_fails_closed(self):
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="token")
        with patch("backend.app.core.auth.settings.supabase_url", ""), patch(
            "backend.app.core.auth.settings.supabase_anon_key", ""
        ):
            with self.assertRaises(HTTPException) as raised:
                get_current_user(credentials=credentials, db=Mock())
        self.assertEqual(raised.exception.status_code, 503)

    def test_supabase_user_is_saved_as_profile(self):
        user_id = uuid4()
        db = Mock()
        db.get.return_value = None
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="verified-token")
        provider_response = Mock(status_code=200)
        provider_response.json.return_value = {
            "id": str(user_id),
            "email": "farmer@example.test",
            "phone": "+911234567890",
            "user_metadata": {"full_name": "Field Farmer", "avatar_url": "https://example.test/photo.png"},
        }
        with patch("backend.app.core.auth.settings.supabase_url", "https://auth.example.test"), patch(
            "backend.app.core.auth.settings.supabase_anon_key", "public-anon-key"
        ), patch("backend.app.core.auth.httpx.get", return_value=provider_response) as provider:
            principal = get_current_user(credentials=credentials, db=db)

        self.assertEqual(principal.id, user_id)
        self.assertEqual(principal.email, "farmer@example.test")
        profile = db.add.call_args.args[0]
        self.assertEqual(profile.id, user_id)
        self.assertEqual(profile.name, "Field Farmer")
        self.assertEqual(profile.role, "farmer")
        db.commit.assert_called_once()
        self.assertEqual(provider.call_args.args[0], "https://auth.example.test/auth/v1/user")
        self.assertEqual(provider.call_args.kwargs["headers"]["Authorization"], "Bearer verified-token")

    def test_invalid_supabase_token_is_rejected(self):
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="bad-token")
        db = Mock()
        with patch("backend.app.core.auth.settings.supabase_url", "https://auth.example.test"), patch(
            "backend.app.core.auth.settings.supabase_anon_key", "public-anon-key"
        ), patch("backend.app.core.auth.httpx.get", return_value=Mock(status_code=401)):
            with self.assertRaises(HTTPException) as raised:
                get_current_user(credentials=credentials, db=db)
        self.assertEqual(raised.exception.status_code, 401)
        db.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
