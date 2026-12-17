"""Lossless Excel backup and restore for routes, stops, assignments, and paths."""

from __future__ import annotations

import json
from datetime import datetime, time, timezone
from io import BytesIO
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from openpyxl import Workbook, load_workbook
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import Bus, Driver, Route, RouteStop, Stop, User
from backend.models_route_studio import TraceSession
from backend.routes.assignments import apply_route_assignment
from backend.routes.route_stops import remove_route_stop_records
from backend.schemas import RouteAssignmentUpdate
from backend.security import require_management
from backend.services.generated_codes import lock_generated_code_writes
from backend.services.stop_codes import lock_stop_code_writes


router = APIRouter(prefix="/api/routes/backup", tags=["Route Backup"])

BACKUP_FORMAT = "BusTrack Route Backup"
BACKUP_VERSION = 1
MAX_BACKUP_BYTES = 25 * 1024 * 1024

ROUTE_HEADERS = (
    "Route Code", "Route Name", "Bus Number", "Driver Code",
    "Departure Time", "Arrival Time", "Status", "Total Stops",
    "Created At", "Updated At",
)
STOP_HEADERS = (
    "Route Code", "Sequence", "Stop Code", "Stop Name", "Latitude",
    "Longitude", "Geofence Radius", "Stop Status", "Scheduled Time",
    "Fare", "Distance From Previous", "Estimated Minutes",
    "Stop Created At", "Stop Updated At",
)
TRACE_HEADERS = (
    "Route Code", "Trace ID", "Trace Name", "User ID", "Bus Number",
    "Original Bus ID", "Revision", "Source", "Capture Window",
    "Created At", "Ended At", "Geometry Source",
)
TRACE_POINT_HEADERS = (
    "Route Code", "Trace ID", "Path Type", "Sequence", "Longitude", "Latitude",
)
TRACE_STOP_HEADERS = (
    "Route Code", "Trace ID", "Sequence", "Stop Name", "Latitude", "Longitude", "Geofence Radius",
)
TRACE_GUIDE_HEADERS = (
    "Route Code", "Trace ID", "Sequence", "Segment", "Latitude", "Longitude",
)


def _time_text(value: time | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, time):
        return value.strftime("%H:%M:%S")
    return str(value)


def _datetime_text(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _route_plan(trace: TraceSession) -> dict[str, Any]:
    geometry = json.loads(trace.geometry_json or "[]")
    stored = json.loads(trace.stops_json or "[]")
    if isinstance(stored, list):
        return {
            "stops": stored,
            "guide_points": [],
            "geometry_source": "trace",
            "source_geometry": geometry,
        }
    if not isinstance(stored, dict):
        stored = {}
    return {
        "stops": stored.get("stops", []),
        "guide_points": stored.get("guide_points", []),
        "geometry_source": stored.get("geometry_source", "trace"),
        "source_geometry": stored.get("source_geometry") or geometry,
    }


def build_route_backup_workbook(db: Session) -> Workbook:
    workbook = Workbook()
    info = workbook.active
    info.title = "Backup Info"
    info.append(["Format", BACKUP_FORMAT])
    info.append(["Version", BACKUP_VERSION])
    info.append(["Exported At", datetime.now(timezone.utc).isoformat()])

    routes_sheet = workbook.create_sheet("Routes")
    routes_sheet.append(ROUTE_HEADERS)
    stops_sheet = workbook.create_sheet("Route Stops")
    stops_sheet.append(STOP_HEADERS)
    traces_sheet = workbook.create_sheet("Traces")
    traces_sheet.append(TRACE_HEADERS)
    geometry_sheet = workbook.create_sheet("Trace Geometry")
    geometry_sheet.append(TRACE_POINT_HEADERS)
    trace_stops_sheet = workbook.create_sheet("Trace Stops")
    trace_stops_sheet.append(TRACE_STOP_HEADERS)
    guides_sheet = workbook.create_sheet("Trace Guides")
    guides_sheet.append(TRACE_GUIDE_HEADERS)

    routes = db.query(Route).order_by(Route.route_code, Route.id).all()
    for route in routes:
        bus = db.get(Bus, route.bus_id) if route.bus_id else None
        driver = db.get(Driver, route.driver_id) if route.driver_id else None
        route_stops = (
            db.query(RouteStop)
            .filter(RouteStop.route_id == route.id)
            .order_by(RouteStop.sequence, RouteStop.id)
            .all()
        )
        routes_sheet.append([
            route.route_code, route.route_name, bus.bus_number if bus else None,
            driver.driver_code if driver else None, _time_text(route.departure_time),
            _time_text(route.arrival_time), route.status, len(route_stops),
            _datetime_text(route.created_at), _datetime_text(route.updated_at),
        ])
        for item in route_stops:
            stop = item.stop
            stops_sheet.append([
                route.route_code, item.sequence, stop.stop_code, stop.stop_name,
                stop.latitude, stop.longitude, stop.radius, stop.status,
                item.scheduled_time, item.fare, item.distance_from_previous,
                item.estimated_minutes, _datetime_text(stop.created_at),
                _datetime_text(stop.updated_at),
            ])

        traces = (
            db.query(TraceSession)
            .filter(TraceSession.route_id == route.id, TraceSession.status == "PUBLISHED")
            .order_by(TraceSession.created_at, TraceSession.id)
            .all()
        )
        for trace in traces:
            trace_bus = db.get(Bus, trace.bus_id)
            plan = _route_plan(trace)
            traces_sheet.append([
                route.route_code, trace.id, trace.name, trace.user_id,
                trace_bus.bus_number if trace_bus else None, trace.bus_id,
                trace.revision, trace.source, trace.capture_window,
                _datetime_text(trace.created_at), _datetime_text(trace.ended_at),
                plan["geometry_source"],
            ])
            for path_type, points in (
                ("geometry", json.loads(trace.geometry_json or "[]")),
                ("source_geometry", plan["source_geometry"]),
            ):
                for sequence, point in enumerate(points or [], 1):
                    if isinstance(point, list) and len(point) >= 2:
                        geometry_sheet.append([
                            route.route_code, trace.id, path_type, sequence,
                            point[0], point[1],
                        ])
            for sequence, stop in enumerate(plan["stops"], 1):
                trace_stops_sheet.append([
                    route.route_code, trace.id, sequence, stop.get("name"),
                    stop.get("latitude"), stop.get("longitude"), stop.get("radius", 250),
                ])
            for sequence, guide in enumerate(plan["guide_points"], 1):
                guides_sheet.append([
                    route.route_code, trace.id, sequence, guide.get("segment"),
                    guide.get("latitude"), guide.get("longitude"),
                ])

    for sheet in workbook.worksheets:
        sheet.freeze_panes = "A2" if sheet.max_row > 1 else None
        sheet.auto_filter.ref = sheet.dimensions if sheet.max_column > 1 else None
    return workbook


@router.get("/export")
def export_route_backup(
    db: Session = Depends(get_db),
    _current_user=Depends(require_management),
):
    workbook = build_route_backup_workbook(db)
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    filename = f"BusTrack-routes-{datetime.now(timezone.utc).date().isoformat()}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _rows(sheet, expected: tuple[str, ...]) -> list[dict[str, Any]]:
    values = list(sheet.iter_rows(values_only=True))
    if not values:
        raise HTTPException(400, f'The "{sheet.title}" sheet is empty.')
    headers = [str(value or "").strip() for value in values[0]]
    missing = [header for header in expected if header not in headers]
    if missing:
        raise HTTPException(400, f'{sheet.title} is missing columns: {", ".join(missing)}')
    indexes = {header: headers.index(header) for header in expected}
    return [
        {header: row[index] if index < len(row) else None for header, index in indexes.items()}
        for row in values[1:]
        if any(value not in (None, "") for value in row)
    ]


def _parse_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError as error:
        raise HTTPException(422, f"Invalid backup date/time: {value}") from error


def _parse_time(value: Any) -> time | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.time().replace(microsecond=0)
    if isinstance(value, time):
        return value.replace(microsecond=0)
    try:
        return time.fromisoformat(str(value))
    except ValueError as error:
        raise HTTPException(422, f"Invalid route time: {value}") from error


def _integer(value: Any, label: str, *, minimum: int = 0) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError) as error:
        raise HTTPException(422, f"{label} must be a whole number.") from error
    if result < minimum:
        raise HTTPException(422, f"{label} must be at least {minimum}.")
    return result


def _number(value: Any, label: str) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as error:
        raise HTTPException(422, f"{label} must be a number.") from error


async def read_route_backup(file: UploadFile) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(400, "Select a BusTrack route backup (.xlsx) file.")
    content = await file.read()
    if not content or len(content) > MAX_BACKUP_BYTES:
        raise HTTPException(400, "The route backup is empty or exceeds the 25 MB limit.")
    try:
        workbook = load_workbook(BytesIO(content), data_only=True, read_only=True)
    except Exception as error:
        raise HTTPException(400, "The selected file is not a valid Excel workbook.") from error

    required_sheets = {
        "Backup Info", "Routes", "Route Stops", "Traces", "Trace Geometry",
        "Trace Stops", "Trace Guides",
    }
    missing_sheets = sorted(required_sheets - set(workbook.sheetnames))
    if missing_sheets:
        raise HTTPException(400, f"This is not a complete BusTrack route backup. Missing: {', '.join(missing_sheets)}")
    info = {
        str(row[0]).strip(): row[1]
        for row in workbook["Backup Info"].iter_rows(values_only=True)
        if len(row) >= 2 and row[0] not in (None, "")
    }
    if info.get("Format") != BACKUP_FORMAT or int(info.get("Version", 0)) != BACKUP_VERSION:
        raise HTTPException(400, "This route backup format is not supported.")

    return {
        "info": info,
        "routes": _rows(workbook["Routes"], ROUTE_HEADERS),
        "stops": _rows(workbook["Route Stops"], STOP_HEADERS),
        "traces": _rows(workbook["Traces"], TRACE_HEADERS),
        "geometry": _rows(workbook["Trace Geometry"], TRACE_POINT_HEADERS),
        "trace_stops": _rows(workbook["Trace Stops"], TRACE_STOP_HEADERS),
        "guides": _rows(workbook["Trace Guides"], TRACE_GUIDE_HEADERS),
    }


def _validate_backup(data: dict[str, Any]) -> None:
    codes: set[str] = set()
    names: set[str] = set()
    assigned_buses: set[str] = set()
    assigned_drivers: set[str] = set()
    for row in data["routes"]:
        code = str(row["Route Code"] or "").strip()
        name = str(row["Route Name"] or "").strip()
        if not code or not name:
            raise HTTPException(422, "Every backed-up route requires a route code and route name.")
        if code.casefold() in codes or name.casefold() in names:
            raise HTTPException(422, f"The backup contains a duplicate route code or name: {code} / {name}")
        codes.add(code.casefold())
        names.add(name.casefold())
        bus_number = str(row["Bus Number"] or "").strip().casefold()
        driver_code = str(row["Driver Code"] or "").strip().casefold()
        if bus_number and bus_number in assigned_buses:
            raise HTTPException(422, f"The backup assigns bus {row['Bus Number']} to more than one route.")
        if driver_code and driver_code in assigned_drivers:
            raise HTTPException(422, f"The backup assigns driver {row['Driver Code']} to more than one route.")
        if bus_number:
            assigned_buses.add(bus_number)
        if driver_code:
            assigned_drivers.add(driver_code)
    if not data["routes"]:
        raise HTTPException(422, "The backup contains no routes.")
    unknown = {
        str(row["Route Code"] or "").strip().casefold()
        for section in ("stops", "traces", "geometry", "trace_stops", "guides")
        for row in data[section]
        if str(row["Route Code"] or "").strip().casefold() not in codes
    }
    if unknown:
        raise HTTPException(422, f"Backup rows refer to unknown routes: {', '.join(sorted(unknown))}")


@router.post("/preview")
async def preview_route_backup(
    file: UploadFile = File(...),
    _current_user=Depends(require_management),
):
    data = await read_route_backup(file)
    _validate_backup(data)
    return {
        "success": True,
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "routes": len(data["routes"]),
        "route_stops": len(data["stops"]),
        "traced_routes": len(data["traces"]),
        "geometry_points": len(data["geometry"]),
        "exported_at": data["info"].get("Exported At"),
    }


def _rows_for(data: dict[str, Any], section: str, route_code: str) -> list[dict[str, Any]]:
    return [
        row for row in data[section]
        if str(row["Route Code"] or "").strip().casefold() == route_code.casefold()
    ]


@router.post("/restore")
async def restore_route_backup(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    actor=Depends(require_management),
):
    data = await read_route_backup(file)
    _validate_backup(data)
    created_routes = updated_routes = restored_stops = restored_traces = 0
    unmatched_buses: set[str] = set()
    unmatched_drivers: set[str] = set()

    try:
        lock_stop_code_writes(db)
        lock_generated_code_writes(db, "route")
        route_records: dict[str, Route] = {}
        assignments: list[tuple[Route, int | None, int | None]] = []

        for row in data["routes"]:
            route_code = str(row["Route Code"]).strip()
            route_name = str(row["Route Name"]).strip()
            by_code = db.query(Route).filter(func.lower(Route.route_code) == route_code.casefold()).first()
            by_name = db.query(Route).filter(func.lower(Route.route_name) == route_name.casefold()).first()
            if by_code and by_name and by_code.id != by_name.id:
                raise HTTPException(409, f"Route {route_code} conflicts with an existing route name.")
            if by_code and by_code.route_name.casefold() != route_name.casefold() and by_name is None:
                raise HTTPException(409, f"Route code {route_code} is already used by {by_code.route_name}.")
            route = by_code or by_name
            if route is None:
                route = Route(route_code=route_code, route_name=route_name)
                db.add(route)
                db.flush()
                created_routes += 1
            else:
                route.route_code = route_code
                route.route_name = route_name
                updated_routes += 1

            route.departure_time = _parse_time(row["Departure Time"])
            route.arrival_time = _parse_time(row["Arrival Time"])
            route.status = str(row["Status"] or "Active").strip()
            created_at = _parse_datetime(row["Created At"])
            updated_at = _parse_datetime(row["Updated At"])
            if created_at:
                route.created_at = created_at
            if updated_at:
                route.updated_at = updated_at
            db.flush()
            route_records[route_code.casefold()] = route

            bus_number = str(row["Bus Number"] or "").strip()
            driver_code = str(row["Driver Code"] or "").strip()
            bus = db.query(Bus).filter(func.lower(Bus.bus_number) == bus_number.casefold()).first() if bus_number else None
            driver = db.query(Driver).filter(func.lower(Driver.driver_code) == driver_code.casefold()).first() if driver_code else None
            if bus_number and bus is None:
                unmatched_buses.add(bus_number)
            if driver_code and driver is None:
                unmatched_drivers.add(driver_code)
            assignments.append((route, bus.id if bus else None, driver.id if driver else None))

            stop_rows = sorted(
                _rows_for(data, "stops", route_code),
                key=lambda item: _integer(item["Sequence"], "Stop sequence", minimum=1),
            )
            stop_codes: set[str] = set()
            resolved: list[tuple[Stop, dict[str, Any]]] = []
            for stop_row in stop_rows:
                stop_code = str(stop_row["Stop Code"] or "").strip()
                stop_name = str(stop_row["Stop Name"] or "").strip()
                if not stop_code or not stop_name:
                    raise HTTPException(422, f"Route {route_code} has a stop without a code or name.")
                if stop_code.casefold() in stop_codes:
                    raise HTTPException(422, f"Route {route_code} contains duplicate stop code {stop_code}.")
                stop_codes.add(stop_code.casefold())
                stop = db.query(Stop).filter(func.lower(Stop.stop_code) == stop_code.casefold()).first()
                if stop is None:
                    stop = Stop(stop_code=stop_code, stop_name=stop_name)
                    db.add(stop)
                    db.flush()
                stop.stop_name = stop_name
                stop.latitude = _number(stop_row["Latitude"], f"{stop_code} latitude")
                stop.longitude = _number(stop_row["Longitude"], f"{stop_code} longitude")
                stop.radius = _integer(stop_row["Geofence Radius"], f"{stop_code} geofence radius", minimum=10)
                stop.status = str(stop_row["Stop Status"] or "Active").strip()
                stop_created_at = _parse_datetime(stop_row["Stop Created At"])
                stop_updated_at = _parse_datetime(stop_row["Stop Updated At"])
                if stop_created_at:
                    stop.created_at = stop_created_at
                if stop_updated_at:
                    stop.updated_at = stop_updated_at
                db.flush()
                resolved.append((stop, stop_row))

            existing = db.query(RouteStop).filter(RouteStop.route_id == route.id).all()
            existing_by_stop = {item.stop_id: item for item in existing}
            resolved_ids = {stop.id for stop, _row in resolved}
            remove_route_stop_records(db, [item for item in existing if item.stop_id not in resolved_ids])
            for position, (stop, stop_row) in enumerate(resolved, 1):
                item = existing_by_stop.get(stop.id)
                if item is None:
                    item = RouteStop(route_id=route.id, stop_id=stop.id)
                    db.add(item)
                item.sequence = position
                item.scheduled_time = str(stop_row["Scheduled Time"]).strip() if stop_row["Scheduled Time"] not in (None, "") else None
                item.fare = _number(stop_row["Fare"], f"{stop.stop_code} fare")
                item.distance_from_previous = _number(stop_row["Distance From Previous"], f"{stop.stop_code} distance")
                item.estimated_minutes = (
                    _integer(stop_row["Estimated Minutes"], f"{stop.stop_code} estimated minutes")
                    if stop_row["Estimated Minutes"] not in (None, "") else None
                )
                restored_stops += 1
            route.total_stops = len(resolved)

        for route, bus_id, driver_id in assignments:
            apply_route_assignment(
                route.id,
                RouteAssignmentUpdate(bus_id=bus_id, driver_id=driver_id),
                db,
                actor,
            )

        backed_up_trace_ids = {str(row["Trace ID"]).strip() for row in data["traces"]}
        for route in route_records.values():
            for stale in db.query(TraceSession).filter(
                TraceSession.route_id == route.id,
                TraceSession.status == "PUBLISHED",
            ):
                if stale.id not in backed_up_trace_ids:
                    stale.route_id = None

        for trace_row in data["traces"]:
            route_code = str(trace_row["Route Code"]).strip()
            route = route_records[route_code.casefold()]
            trace_id = str(trace_row["Trace ID"] or "").strip()
            if not trace_id:
                raise HTTPException(422, f"Route {route_code} contains a trace without an ID.")
            bus_number = str(trace_row["Bus Number"] or "").strip()
            trace_bus = db.query(Bus).filter(func.lower(Bus.bus_number) == bus_number.casefold()).first() if bus_number else None
            original_bus_id = _integer(trace_row["Original Bus ID"], "Original bus ID") if trace_row["Original Bus ID"] not in (None, "") else None
            if trace_bus is None and original_bus_id is not None:
                trace_bus = db.get(Bus, original_bus_id)
            if trace_bus is None and route.bus_id:
                trace_bus = db.get(Bus, route.bus_id)
            if trace_bus is None:
                if bus_number:
                    unmatched_buses.add(bus_number)
                continue

            paths: dict[str, list[list[float]]] = {}
            geometry_rows = sorted(
                [row for row in data["geometry"] if str(row["Trace ID"]).strip() == trace_id],
                key=lambda item: (str(item["Path Type"]), _integer(item["Sequence"], "Geometry sequence", minimum=1)),
            )
            for point in geometry_rows:
                path_type = str(point["Path Type"] or "geometry").strip()
                paths.setdefault(path_type, []).append([
                    float(point["Longitude"]), float(point["Latitude"]),
                ])
            geometry = paths.get("geometry", [])
            if len(geometry) < 2:
                raise HTTPException(422, f"Trace {trace_id} does not contain a complete route line.")
            trace_stops = sorted(
                [row for row in data["trace_stops"] if str(row["Trace ID"]).strip() == trace_id],
                key=lambda item: _integer(item["Sequence"], "Trace stop sequence", minimum=1),
            )
            stops_plan = [{
                "name": str(item["Stop Name"] or "").strip(),
                "latitude": float(item["Latitude"]),
                "longitude": float(item["Longitude"]),
                "radius": _integer(item["Geofence Radius"], "Trace stop radius", minimum=10),
            } for item in trace_stops]
            guide_rows = sorted(
                [row for row in data["guides"] if str(row["Trace ID"]).strip() == trace_id],
                key=lambda item: _integer(item["Sequence"], "Guide sequence", minimum=1),
            )
            guides = [{
                "segment": _integer(item["Segment"], "Guide segment"),
                "latitude": float(item["Latitude"]),
                "longitude": float(item["Longitude"]),
            } for item in guide_rows]
            plan = {
                "stops": stops_plan,
                "guide_points": guides,
                "geometry_source": str(trace_row["Geometry Source"] or "trace"),
                "source_geometry": paths.get("source_geometry") or geometry,
            }
            trace = db.get(TraceSession, trace_id)
            user_id = _integer(trace_row["User ID"], "Trace user ID")
            if db.get(User, user_id) is None:
                user_id = actor.id
            if trace is None:
                trace = TraceSession(id=trace_id, user_id=user_id, bus_id=trace_bus.id, name=str(trace_row["Trace Name"] or route.route_name))
                db.add(trace)
            trace.user_id = user_id
            trace.bus_id = trace_bus.id
            trace.route_id = route.id
            trace.status = "PUBLISHED"
            trace.name = str(trace_row["Trace Name"] or route.route_name).strip()
            trace.revision = _integer(trace_row["Revision"], "Trace revision", minimum=1)
            trace.source = str(trace_row["Source"] or "phone").strip()
            trace.capture_window = str(trace_row["Capture Window"]).strip() if trace_row["Capture Window"] not in (None, "") else None
            trace.created_at = _parse_datetime(trace_row["Created At"]) or datetime.now(timezone.utc)
            trace.ended_at = _parse_datetime(trace_row["Ended At"])
            trace.geometry_json = json.dumps(geometry)
            trace.stops_json = json.dumps(plan)
            restored_traces += 1

        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as error:
        db.rollback()
        raise HTTPException(422, f"Route backup restore failed: {error}") from error

    return {
        "success": True,
        "routes_created": created_routes,
        "routes_updated": updated_routes,
        "route_stops_restored": restored_stops,
        "traces_restored": restored_traces,
        "unmatched_buses": sorted(unmatched_buses),
        "unmatched_drivers": sorted(unmatched_drivers),
        "message": "BusTrack route backup restored successfully.",
    }
