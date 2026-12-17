"""Round-trip coverage for lossless route backup and restore."""

from __future__ import annotations

import asyncio
from datetime import date, time
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from fastapi import UploadFile
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import backend.models  # noqa: F401
import backend.routes.models_tracking  # noqa: F401
from backend.database import Base
from backend.models import Bus, Driver, Route, RouteStop, Stop, User
from backend.models_route_studio import TraceSession
from backend.routes.route_backup import (
    export_route_backup,
    preview_route_backup,
    restore_route_backup,
)


async def response_bytes(response) -> bytes:
    return b"".join([chunk async for chunk in response.body_iterator])


class RouteBackupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.database_path = Path(tempfile.gettempdir()) / f"route_backup_{uuid4().hex}.db"
        cls.engine = create_engine(
            f"sqlite:///{cls.database_path.as_posix()}",
            connect_args={"check_same_thread": False, "timeout": 30},
        )
        cls.session_factory = sessionmaker(bind=cls.engine, autoflush=False)
        Base.metadata.create_all(bind=cls.engine)

    @classmethod
    def tearDownClass(cls) -> None:
        Base.metadata.drop_all(bind=cls.engine)
        cls.engine.dispose()
        cls.database_path.unlink(missing_ok=True)

    def setUp(self) -> None:
        Base.metadata.drop_all(bind=self.engine)
        Base.metadata.create_all(bind=self.engine)

    def _seed(self, db):
        user = User(
            username="backup.driver",
            password_hash="unused",
            full_name="Backup Driver",
            role="Driver",
            status="Active",
        )
        db.add(user)
        db.flush()
        driver = Driver(
            user_id=user.id,
            driver_code="DRV007",
            license_number="BACKUP-LIC-007",
            license_expiry=date(2032, 1, 1),
            status="Available",
        )
        bus = Bus(
            bus_number="BUS-007",
            registration_number="KL-07-BACKUP",
            capacity=45,
            manufacturer="Test",
            model="Coach",
            year=2026,
            fuel_type="Diesel",
            status="Active",
        )
        db.add_all([driver, bus])
        db.flush()
        route = Route(
            route_code="RT007",
            route_name="Lossless Route",
            bus_id=bus.id,
            driver_id=driver.id,
            departure_time=time(7, 5),
            arrival_time=time(9, 10),
            status="Inactive",
            total_stops=2,
        )
        stops = [
            Stop(stop_code="ST007", stop_name="Start", latitude=10.1, longitude=76.1, radius=250, status="Active"),
            Stop(stop_code="ST008", stop_name="End", latitude=10.2, longitude=76.2, radius=325, status="Inactive"),
        ]
        db.add_all([route, *stops])
        db.flush()
        db.add_all([
            RouteStop(
                route_id=route.id,
                stop_id=stops[0].id,
                sequence=1,
                scheduled_time="07:05",
                fare=10.5,
                distance_from_previous=0.0,
                estimated_minutes=0,
            ),
            RouteStop(
                route_id=route.id,
                stop_id=stops[1].id,
                sequence=2,
                scheduled_time="07:35",
                fare=25.0,
                distance_from_previous=12.4,
                estimated_minutes=30,
            ),
        ])
        trace_id = str(uuid4())
        geometry = [[76.1, 10.1], [76.15, 10.15], [76.2, 10.2]]
        source_geometry = [[76.1, 10.1], [76.14, 10.14], [76.2, 10.2]]
        db.add(TraceSession(
            id=trace_id,
            user_id=user.id,
            bus_id=bus.id,
            route_id=route.id,
            status="PUBLISHED",
            name="Lossless Trace",
            revision=4,
            geometry_json=json.dumps(geometry),
            stops_json=json.dumps({
                "stops": [
                    {"name": "Start", "latitude": 10.1, "longitude": 76.1, "radius": 250},
                    {"name": "End", "latitude": 10.2, "longitude": 76.2, "radius": 325},
                ],
                "guide_points": [{"segment": 0, "latitude": 10.15, "longitude": 76.15}],
                "geometry_source": "road",
                "source_geometry": source_geometry,
            }),
            source="provider_gps",
            capture_window="2026-12-17-morning",
        ))
        db.commit()
        return user, driver, bus, route, trace_id, geometry, source_geometry

    def test_full_backup_round_trip_preserves_route_stop_and_path_details(self) -> None:
        with self.session_factory() as db:
            user, driver, bus, route, trace_id, geometry, source_geometry = self._seed(db)
            response = export_route_backup(db, user)
            backup = asyncio.run(response_bytes(response))

            workbook = load_workbook(BytesIO(backup), data_only=True)
            self.assertEqual(
                set(workbook.sheetnames),
                {"Backup Info", "Routes", "Route Stops", "Traces", "Trace Geometry", "Trace Stops", "Trace Guides"},
            )
            preview = asyncio.run(preview_route_backup(
                UploadFile(filename="routes.xlsx", file=BytesIO(backup)),
                user,
            ))
            self.assertEqual(
                (preview["routes"], preview["route_stops"], preview["traced_routes"], preview["geometry_points"]),
                (1, 2, 1, 6),
            )

            db.query(TraceSession).delete()
            db.query(RouteStop).delete()
            db.query(Route).delete()
            db.query(Stop).delete()
            db.commit()

            result = asyncio.run(restore_route_backup(
                UploadFile(filename="routes.xlsx", file=BytesIO(backup)),
                db,
                user,
            ))
            self.assertEqual(result["routes_created"], 1)
            self.assertEqual(result["route_stops_restored"], 2)
            self.assertEqual(result["traces_restored"], 1)
            self.assertEqual(result["unmatched_buses"], [])
            self.assertEqual(result["unmatched_drivers"], [])

            restored = db.query(Route).filter_by(route_code="RT007").one()
            self.assertEqual(
                (restored.route_name, restored.bus_id, restored.driver_id, restored.departure_time, restored.arrival_time, restored.status),
                ("Lossless Route", bus.id, driver.id, time(7, 5), time(9, 10), "Inactive"),
            )
            ordered = db.query(RouteStop).filter_by(route_id=restored.id).order_by(RouteStop.sequence).all()
            self.assertEqual([item.stop.stop_code for item in ordered], ["ST007", "ST008"])
            self.assertEqual([item.stop.radius for item in ordered], [250, 325])
            self.assertEqual(
                (ordered[1].scheduled_time, ordered[1].fare, ordered[1].distance_from_previous, ordered[1].estimated_minutes),
                ("07:35", 25.0, 12.4, 30),
            )
            trace = db.get(TraceSession, trace_id)
            self.assertEqual(trace.route_id, restored.id)
            self.assertEqual(json.loads(trace.geometry_json), geometry)
            plan = json.loads(trace.stops_json)
            self.assertEqual(plan["geometry_source"], "road")
            self.assertEqual(plan["source_geometry"], source_geometry)
            self.assertEqual(plan["guide_points"], [{"segment": 0, "latitude": 10.15, "longitude": 76.15}])

    def test_restore_is_idempotent_and_updates_matching_codes(self) -> None:
        with self.session_factory() as db:
            user, _driver, _bus, _route, _trace_id, _geometry, _source_geometry = self._seed(db)
            response = export_route_backup(db, user)
            backup = asyncio.run(response_bytes(response))

            first = asyncio.run(restore_route_backup(
                UploadFile(filename="routes.xlsx", file=BytesIO(backup)), db, user,
            ))
            second = asyncio.run(restore_route_backup(
                UploadFile(filename="routes.xlsx", file=BytesIO(backup)), db, user,
            ))

            self.assertEqual((first["routes_created"], first["routes_updated"]), (0, 1))
            self.assertEqual((second["routes_created"], second["routes_updated"]), (0, 1))
            self.assertEqual(db.query(Route).count(), 1)
            self.assertEqual(db.query(Stop).count(), 2)
            self.assertEqual(db.query(RouteStop).count(), 2)
            self.assertEqual(db.query(TraceSession).count(), 1)


if __name__ == "__main__":
    unittest.main()
