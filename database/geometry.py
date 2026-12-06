import json

from sqlalchemy import String, type_coerce
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.types import UserDefinedType


class _AsGeoJSON(FunctionElement):
    type = String()
    inherit_cache = True


class _FromWKT(FunctionElement):
    type = String()
    inherit_cache = True


@compiles(_FromWKT)
def _compile_from_wkt(element, compiler, **_kwargs):
    bindvalue = list(element.clauses)[0]
    return f"ST_GeomFromText({compiler.process(bindvalue, skip_bind_expression=True)}, 4326)"


@compiles(_FromWKT, "sqlite")
def _compile_from_wkt_sqlite(element, compiler, **_kwargs):
    return compiler.process(list(element.clauses)[0], skip_bind_expression=True)


@compiles(_AsGeoJSON)
def _compile_as_geojson(element, compiler, **_kwargs):
    return f"ST_AsGeoJSON({compiler.process(list(element.clauses)[0])})"


@compiles(_AsGeoJSON, "sqlite")
def _compile_as_geojson_sqlite(element, compiler, **_kwargs):
    return compiler.process(list(element.clauses)[0])


class Polygon4326(UserDefinedType):
    """PostGIS polygon whose Python representation is GeoJSON."""

    cache_ok = True

    def get_col_spec(self, **_kw):
        return "geometry(Polygon,4326)"

    def bind_processor(self, dialect):
        def to_wkt(value):
            if value is None:
                return None
            if getattr(dialect, "name", "postgresql") == "sqlite":
                return json.dumps(value)
            rings = value["coordinates"]
            encoded = []
            for ring in rings:
                encoded.append(", ".join(f"{float(point[0])} {float(point[1])}" for point in ring))
            return "POLYGON (" + ", ".join(f"({ring})" for ring in encoded) + ")"

        return to_wkt

    def bind_expression(self, bindvalue):
        return _FromWKT(bindvalue)

    def column_expression(self, column):
        return type_coerce(_AsGeoJSON(column), self)

    def result_processor(self, dialect, _coltype):
        def parse_geojson(value):
            if value is None:
                return None
            if getattr(dialect, "name", "postgresql") == "sqlite":
                return json.loads(value) if isinstance(value, str) else value
            return json.loads(value) if isinstance(value, str) else value

        return parse_geojson


@compiles(Polygon4326, "sqlite")
def _compile_polygon_sqlite(_type, _compiler, **_kwargs):
    return "JSON"


class Point4326(UserDefinedType):
    """PostGIS point whose Python representation is GeoJSON ``{"type": "Point", "coordinates": [lon, lat]}``.

    Mirrors Polygon4326: WKT on the way in, ST_AsGeoJSON on the way out, JSON on SQLite.
    """

    cache_ok = True

    def get_col_spec(self, **_kw):
        return "geometry(Point,4326)"

    def bind_processor(self, dialect):
        def to_wkt(value):
            if value is None:
                return None
            if getattr(dialect, "name", "postgresql") == "sqlite":
                return json.dumps(value)
            lon, lat = value["coordinates"][:2]
            return f"POINT ({float(lon)} {float(lat)})"

        return to_wkt

    def bind_expression(self, bindvalue):
        return _FromWKT(bindvalue)

    def column_expression(self, column):
        return type_coerce(_AsGeoJSON(column), self)

    def result_processor(self, dialect, _coltype):
        def parse_geojson(value):
            if value is None:
                return None
            return json.loads(value) if isinstance(value, str) else value

        return parse_geojson


@compiles(Point4326, "sqlite")
def _compile_point_sqlite(_type, _compiler, **_kwargs):
    return "JSON"
