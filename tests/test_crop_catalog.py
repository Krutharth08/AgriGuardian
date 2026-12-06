import unittest
from unittest.mock import Mock

from fastapi import HTTPException

from backend.app.api.v1.crop_cycles import _resolve_crop, _validate_stage
from backend.app.schemas.crop_cycle import CropCycleUpdate
from pydantic import ValidationError


class CropCatalogTests(unittest.TestCase):
    def setUp(self):
        self.rice = Mock(name="rice")
        self.rice.name = "Rice"
        self.rice.aliases = ["Paddy"]
        self.rice.growth_stages = ["not_recorded", "sowing", "vegetative", "flowering"]
        self.db = Mock()
        self.db.scalars.return_value.all.return_value = [self.rice]

    def test_alias_resolves_to_canonical_database_crop(self):
        self.assertIs(_resolve_crop(" pAdDy ", self.db), self.rice)

    def test_growth_stage_is_validated_against_crop_record(self):
        self.assertEqual(_validate_stage(self.rice, "FLOWERING"), "flowering")
        with self.assertRaises(HTTPException) as raised:
            _validate_stage(self.rice, "fruiting")
        self.assertEqual(raised.exception.status_code, 422)

    def test_required_crop_cycle_fields_cannot_be_cleared(self):
        with self.assertRaises(ValidationError):
            CropCycleUpdate(status=None)


if __name__ == "__main__":
    unittest.main()
