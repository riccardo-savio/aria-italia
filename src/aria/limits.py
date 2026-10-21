"""Legal limits / reference values for the four pollutants."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Limit:
    pollutant: str
    statistic: Literal["daily_mean", "daily_max_hour", "daily_max_8h"]
    value: float
    unit: str
    yearly_allowance: int
    allowance_unit: Literal["days", "hours"]
    label: str


LIMITS: dict[str, Limit] = {
    "PM10": Limit(
        "PM10",
        "daily_mean",
        50,
        "µg/m³",
        35,
        "days",
        "limite giornaliero 50 µg/m³",
    ),
    "PM2.5": Limit(
        "PM2.5",
        "daily_mean",
        25,
        "µg/m³",
        18,
        "days",
        "riferimento giornaliero 25 µg/m³ (dir. UE 2030)",
    ),
    "NO2": Limit(
        "NO2",
        "daily_max_hour",
        200,
        "µg/m³",
        18,
        "hours",
        "limite orario 200 µg/m³",
    ),
    "O3": Limit(
        "O3",
        "daily_max_8h",
        120,
        "µg/m³",
        25,
        "days",
        "valore obiettivo 120 µg/m³ (media max su 8 ore)",
    ),
}


def level(value: float, limit: float) -> Literal["ok", "near", "over"]:
    """Map colour level: ok <= 0.8*limit, near <= limit, over > limit."""
    if value <= 0.8 * limit:
        return "ok"
    if value <= limit:
        return "near"
    return "over"
