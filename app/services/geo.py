import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.core.config import settings

EARTH_RADIUS_KM = 6371.0


@dataclass(frozen=True)
class GeoCheckResult:
    is_impossible: bool
    distance_km: float
    speed_kmh: float
    is_simultaneous: bool = False


def parse_timestamp(ts: str | datetime) -> datetime:
    """Converte datetime ou ISO-8601 para datetime aware em UTC."""
    if isinstance(ts, datetime):
        dt = ts
    elif isinstance(ts, str):
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    else:
        raise ValueError(f"Formato de timestamp inválido: {ts}")

    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def calculate_haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calcula a distância ortodrômica (em km) entre duas coordenadas geográficas."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    a = math.sin(delta_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * (
        math.sin(delta_lambda / 2.0) ** 2
    )
    a = min(1.0, max(0.0, a))

    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return round(EARTH_RADIUS_KM * c, 2)


def check_impossible_travel(
    last_tx: dict[str, Any],
    current_tx: dict[str, Any],
    max_kmh: float | None = None,
    simultaneous_window_seconds: float | None = None,
    simultaneous_max_distance_km: float | None = None,
) -> GeoCheckResult:
    """Detecta viagem impossível ou uso simultâneo distante (função pura)."""
    max_speed = max_kmh if max_kmh is not None else settings.FRAUD_MAX_TRAVEL_SPEED_KMH
    sim_window = (
        simultaneous_window_seconds
        if simultaneous_window_seconds is not None
        else settings.FRAUD_SIMULTANEOUS_WINDOW_SECONDS
    )
    sim_max_dist = (
        simultaneous_max_distance_km
        if simultaneous_max_distance_km is not None
        else settings.FRAUD_SIMULTANEOUS_MAX_DISTANCE_KM
    )

    distance_km = calculate_haversine_distance(
        float(last_tx["latitude"]),
        float(last_tx["longitude"]),
        float(current_tx["latitude"]),
        float(current_tx["longitude"]),
    )

    time1 = parse_timestamp(last_tx["timestamp"])
    time2 = parse_timestamp(current_tx["timestamp"])
    delta_seconds = abs((time2 - time1).total_seconds())

    if delta_seconds < sim_window:
        if distance_km > sim_max_dist:
            return GeoCheckResult(
                is_impossible=True,
                distance_km=distance_km,
                speed_kmh=float("inf"),
                is_simultaneous=True,
            )
        return GeoCheckResult(
            is_impossible=False,
            distance_km=distance_km,
            speed_kmh=0.0,
            is_simultaneous=False,
        )

    delta_hours = delta_seconds / 3600.0
    speed_kmh = round(distance_km / delta_hours, 2)
    return GeoCheckResult(
        is_impossible=speed_kmh > max_speed,
        distance_km=distance_km,
        speed_kmh=speed_kmh,
        is_simultaneous=False,
    )
