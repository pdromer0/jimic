"""The part of `apex_db.json` that jimic uses, and the small snapshot of the day built from it.

The contract is strict about the fields used and blind to the rest of the file: a field that
changes type breaks it, a field that jimic never reads can change freely. Dates are text
(`AAAA-MM-DD`) parsed with ASCII-only patterns. Nothing here reads the clock or a file.

The file is read by parts (`parse_apex`, fix #60): a part that breaks the contract is left out
and only what depends on it goes empty or unknown. The workout planned today comes from the
weekly structure (the format before 1-Dec-2026) or from APEX's note of the day
(`operativa_estado`, the format after), and is «unknown» when neither says it.

The snapshot is what the model sees (never the whole file) and it holds personal data, so its
`repr` hides the workouts, goals and biometrics: logging a snapshot must not leak them.
"""

import math
import re
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, PlainValidator, TypeAdapter, ValidationError
from pydantic_core import PydanticCustomError

DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
SYNC = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2}) ([0-9]{2}):([0-9]{2}):([0-9]{2})")
RECENT_DAYS = 7
"""The window of the recent workouts and of the biometric average: today and the 6 days before."""
IN_PROGRESS = "en curso"
"""The value of `estado` of the goals that count: it is what APEX writes."""
SECTIONS = ("meta", "plan", "entrenamientos", "objetivos", "biometricos")
NOTE = "operativa_estado"
"""APEX's note of the day (format of 1-Dec-2026): optional, and alone it is not enough."""
PARTS = (*SECTIONS, NOTE)
OPTIONAL = frozenset({"biometricos", NOTE})
"""Parts that may be missing from the file without being broken."""
CORE = tuple(part for part in SECTIONS if part not in OPTIONAL)
"""The snapshot is available if one of these can be read: the optional ones alone (`{"biometricos":
{}}`) are no APEX."""


def _parse_date(value: object) -> date:
    match = DATE.fullmatch(value) if isinstance(value, str) else None
    try:
        if match is not None:
            return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        pass
    raise PydanticCustomError("date_format", "date must be YYYY-MM-DD")


def _parse_sync(value: object) -> datetime:
    """`AAAA-MM-DD HH:MM:SS` with no zone: it is read in the zone of the settings later."""
    match = SYNC.fullmatch(value) if isinstance(value, str) else None
    try:
        if match is not None:
            year, month, day, hour, minute, second = (int(part) for part in match.groups())
            return datetime(year, month, day, hour, minute, second)
    except ValueError:
        pass
    raise PydanticCustomError("sync_format", "sync must be YYYY-MM-DD HH:MM:SS")


def _parse_number(value: object) -> float:
    """An `int` or `float` that is finite as a `float` (`bool`, NaN, infinities and ints too big
    for a `float` are errors)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise PydanticCustomError("number_type", "must be a number")
    try:
        number = float(value)
    except OverflowError:
        number = math.inf
    if not math.isfinite(number):
        raise PydanticCustomError("number_not_finite", "must be a finite number")
    return number


ApexDate = Annotated[date, PlainValidator(_parse_date)]
SyncTime = Annotated[datetime, PlainValidator(_parse_sync)]
Number = Annotated[float, PlainValidator(_parse_number)]


class _Used(BaseModel):
    """Strict about what is declared and blind to the rest of the object."""

    model_config = ConfigDict(strict=True, extra="ignore", frozen=True)


class Meta(_Used):
    ultima_actualizacion: SyncTime


class Plan(_Used):
    inicio: ApexDate
    fin: ApexDate
    estructura_semanal: dict[str, str] | None = None
    """The weekly structure; APEX stopped writing it on 1-Dec-2026 (it lives in APEX's code)."""


class Workout(_Used):
    fecha: ApexDate
    tipo: str
    nombre: str
    duracion_min: Number


class Goal(_Used):
    id: str
    desc: str
    meta: str
    prioridad: int
    estado: str
    progreso_pct: Number | None = None


class Reading(_Used):
    fecha: ApexDate
    valor: Number


class Yesterday(_Used):
    fecha: ApexDate


class Note(_Used):
    """`operativa_estado`: the workout of the day APEX synced (`hoy_plan`), which is the day
    after `ayer.fecha`."""

    hoy_plan: str | None
    """`None` (APEX's `PLAN_SEMANAL.get(weekday)`) is a day without a session in its week."""
    ayer: Yesterday


class ApexData(_Used):
    """The parts jimic uses. `None` is a part that could not be read (`parse_apex`); through
    `model_validate`, the whole contract, they are all required except the optional ones."""

    meta: Meta | None
    plan: Plan | None
    entrenamientos: list[Workout] | None
    objetivos: list[Goal] | None
    biometricos: dict[str, list[Reading]] | None = {}
    operativa_estado: Note | None = None


_ADAPTERS: dict[str, TypeAdapter] = {
    "meta": TypeAdapter(Meta),
    "plan": TypeAdapter(Plan),
    "entrenamientos": TypeAdapter(list[Workout]),
    "objetivos": TypeAdapter(list[Goal]),
    "biometricos": TypeAdapter(dict[str, list[Reading]]),
    NOTE: TypeAdapter(Note),
}


def parse_apex(document: object) -> tuple[ApexData, tuple[str, ...]] | str:
    """Each part validated on its own: the data with the broken parts as `None`, and the names
    of those parts in the order of `PARTS`; or a code when no part of `CORE` is left
    (`invalid_format:root` if it is not an object, else the code of the first broken part)."""
    if not isinstance(document, dict):
        return "invalid_format:root"
    parts: dict[str, object] = {}
    broken: list[str] = []
    for name in PARTS:
        if name not in document and name in OPTIONAL:
            continue
        try:
            parts[name] = _ADAPTERS[name].validate_python(document.get(name), strict=True)
        except ValidationError:
            broken.append(name)
            parts[name] = None
    if not any(parts.get(name) is not None for name in CORE):
        return f"invalid_format:{broken[0]}" if broken else "invalid_format:root"
    return ApexData.model_validate(parts), tuple(broken)


class TodayWorkout(StrEnum):
    """Whether Pedro trained today, as far as APEX knows."""

    TRAINED = "trained"
    NOT_RECORDED = "not_recorded"
    """APEX synced today and has no workout for today."""
    UNKNOWN = "unknown"
    """APEX last synced before today began: it cannot say."""


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True)


class RecentWorkout(_Out):
    day: date
    type: str
    name: str
    duration_min: float


class ActiveGoal(_Out):
    id: str
    description: str
    target: str
    priority: int
    status: str
    progress_pct: float | None = None


class BiometricSummary(_Out):
    last_date: date
    last_value: float
    average_7d: float | None
    """The mean of the readings in the last 7 days; `None` if there are none."""


class ApexSnapshot(_Out):
    """What jimic knows today from APEX. When `available` is false only the reason is set."""

    available: bool
    unavailable_reason: str | None = None
    """A code (`file_missing`, `invalid_format:objetivos`...), never part of the content."""
    last_sync: datetime | None = None
    """When APEX last synced, in the zone of the settings."""
    planned_today: str | None = None
    """The workout planned for today; `None` outside the plan's block (no plan) or unknown."""
    planned_today_unknown: bool | None = None
    """`True` when there is a plan but nobody says what it brings today (fix #60). Never
    `False`: as `None`, the JSON for the model leaves it out whenever it is known."""
    planned_tomorrow: str | None = Field(default=None, exclude=True)
    """The workout planned for tomorrow (the line «🔮 Mañana» of the close, task 1.16). For the
    code only: it never goes to the model, so what Haiku and the agent see does not change."""
    planned_tomorrow_unknown: bool = Field(default=False, exclude=True)
    """Without the weekly structure tomorrow's workout is not known; for the code only."""
    broken_parts: tuple[str, ...] = Field(default=(), exclude=True)
    """The parts of the file that could not be read (`PARTS`), for the log and the notice."""
    today_workout: TodayWorkout | None = None
    recent_workouts: list[RecentWorkout] = Field(default_factory=list, repr=False)
    goals: list[ActiveGoal] = Field(default_factory=list, repr=False)
    biometrics: dict[str, BiometricSummary] = Field(default_factory=dict, repr=False)

    @classmethod
    def unavailable(cls, reason: str) -> ApexSnapshot:
        return cls(available=False, unavailable_reason=reason)

    def to_json(self) -> str:
        """The compact JSON the model gets (no empty fields)."""
        return self.model_dump_json(exclude_none=True)


type _Planned = tuple[bool, str | None]
"""Whether the workout of a day is known, and which (`None`: no plan)."""


def _from_week(plan: Plan | None, day: date) -> _Planned:
    """The workout of `day` from the weekly structure; outside the plan's block, known: none."""
    if plan is None:
        return False, None
    if not plan.inicio <= day <= plan.fin:
        return True, None
    if plan.estructura_semanal is None:
        return False, None
    # `weekday()` is 0 for Monday, which is how APEX numbers `estructura_semanal`.
    return True, plan.estructura_semanal.get(str(day.weekday()))


def _planned_today(data: ApexData, today: date) -> _Planned:
    """Weekly structure, then APEX's note if it is of `today`, then unknown (decision 161)."""
    known, planned = _from_week(data.plan, today)
    if known:
        return known, planned
    note = data.operativa_estado
    if note is not None and note.ayer.fecha + timedelta(days=1) == today:
        if note.hoy_plan is None:  # no session today in APEX's week: known, no plan
            return True, None
        if note.hoy_plan.strip():
            return True, note.hoy_plan
    return False, None


def build_snapshot(
    data: ApexData, now: datetime, timezone: ZoneInfo, broken: tuple[str, ...] = ()
) -> ApexSnapshot:
    """The snapshot of the day of `now` (aware), in `timezone`; `broken`, the parts left out."""
    today = now.astimezone(timezone).date()
    start_of_day = datetime.combine(today, time.min, tzinfo=timezone)
    last_sync = (
        data.meta.ultima_actualizacion.replace(tzinfo=timezone) if data.meta is not None else None
    )
    first_day = today - timedelta(days=RECENT_DAYS - 1)
    workouts = data.entrenamientos

    known_today, planned = _planned_today(data, today)
    known_tomorrow, tomorrow = _from_week(data.plan, today + timedelta(days=1))

    if last_sync is None or workouts is None or last_sync < start_of_day:
        today_workout = TodayWorkout.UNKNOWN
    elif any(workout.fecha == today for workout in workouts):
        today_workout = TodayWorkout.TRAINED
    else:
        today_workout = TodayWorkout.NOT_RECORDED

    recent = sorted(
        (w for w in workouts or [] if first_day <= w.fecha <= today), key=lambda w: w.fecha
    )
    goals = sorted(
        (g for g in data.objetivos or [] if g.estado == IN_PROGRESS), key=lambda g: g.prioridad
    )

    biometrics = {}
    for name, readings in (data.biometricos or {}).items():
        known = [r for r in readings if r.fecha <= today]
        if not known:
            continue
        # Reversed, so that of two readings of the same day the last one in the file wins.
        last = max(reversed(known), key=lambda r: r.fecha)
        window = [r.valor for r in known if r.fecha >= first_day]
        average = sum(window) / len(window) if window else None
        biometrics[name] = BiometricSummary(
            last_date=last.fecha,
            last_value=last.valor,
            # Finite readings can still add up past the largest `float`.
            average_7d=average if average is not None and math.isfinite(average) else None,
        )

    return ApexSnapshot(
        available=True,
        last_sync=last_sync,
        planned_today=planned,
        planned_today_unknown=None if known_today else True,
        planned_tomorrow=tomorrow,
        planned_tomorrow_unknown=not known_tomorrow,
        broken_parts=broken,
        today_workout=today_workout,
        recent_workouts=[
            RecentWorkout(day=w.fecha, type=w.tipo, name=w.nombre, duration_min=w.duracion_min)
            for w in recent
        ],
        goals=[
            ActiveGoal(
                id=g.id,
                description=g.desc,
                target=g.meta,
                priority=g.prioridad,
                status=g.estado,
                progress_pct=g.progreso_pct,
            )
            for g in goals
        ],
        biometrics=biometrics,
    )
