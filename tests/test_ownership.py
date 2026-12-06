import unittest
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app.core.ownership import get_owned_farm_or_404, get_owned_field_or_404
from database.base import Base
from database.models import Farm, Field, User


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.owner_id = uuid4()
        self.other_id = uuid4()
        now = datetime.now(timezone.utc)
        self.db.add_all([
            User(id=self.owner_id, created_at=now, updated_at=now),
            User(id=self.other_id, created_at=now, updated_at=now),
        ])
        self.farm = Farm(owner_id=self.owner_id, name="Owned farm", owner_name="Farmer", state="Punjab", district="Ludhiana")
        self.db.add(self.farm)
        self.db.flush()
        self.field = Field(farm_id=self.farm.id, name="Field 1", area_hectares=2.0)
        self.db.add(self.field)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_owner_can_resolve_owned_records(self):
        self.assertEqual(get_owned_farm_or_404(self.farm.id, self.owner_id, self.db).id, self.farm.id)
        self.assertEqual(get_owned_field_or_404(self.field.id, self.owner_id, self.db).id, self.field.id)

    def test_other_account_cannot_resolve_farm_or_child_field(self):
        for resolver, record_id in ((get_owned_farm_or_404, self.farm.id), (get_owned_field_or_404, self.field.id)):
            with self.subTest(resolver=resolver.__name__), self.assertRaises(HTTPException) as raised:
                resolver(record_id, self.other_id, self.db)
            self.assertEqual(raised.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
