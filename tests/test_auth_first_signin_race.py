"""First sign-in sends several requests at once; a lost race to create the user row must not be a 500."""
import unittest
from unittest import mock
from uuid import uuid4

from sqlalchemy.exc import IntegrityError

from backend.app.core import auth


class FirstSignInRaceTests(unittest.TestCase):
    def setUp(self):
        auth.reset_token_cache()
        self.addCleanup(auth.reset_token_cache)

    def test_duplicate_insert_uses_existing_row(self):
        user_id = uuid4()
        existing = mock.Mock(name="existing_user")
        existing.name = "Krutharth"
        existing.profile_photo_url = None
        db = mock.Mock()
        db.get.side_effect = [None, existing]
        db.commit.side_effect = [IntegrityError("INSERT", {}, Exception("users_pkey")), None]
        response = mock.Mock(status_code=200)
        response.json.return_value = {"id": str(user_id), "email": "a@example.com", "user_metadata": {}}
        creds = mock.Mock(scheme="Bearer", credentials="token")
        with mock.patch.object(auth.httpx, "get", return_value=response), \
             mock.patch.object(auth.settings, "supabase_url", "https://x.supabase.co"), \
             mock.patch.object(auth.settings, "supabase_anon_key", "anon"):
            result = auth.get_current_user(creds, db)
        self.assertEqual(result.id, user_id)
        db.rollback.assert_called_once()
        self.assertEqual(existing.email, "a@example.com")
        self.assertEqual(db.commit.call_count, 2)


if __name__ == "__main__":
    unittest.main()
