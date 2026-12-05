"""The part of APEX's read-only API (`api/v1`) that jimic uses, and the small snapshot of the day.

APEX publishes one file per part (issue #62): `manifiesto.json`, `plan.json`, `ejecutado.json`,
`objetivos.json` and `biometria.json` (`nutricion.json` is for H3). Its contract only adds fields
within `v1`, so each model is strict about the fields used and blind to the rest: a field that
changes type breaks its file, a field (or a key starting with `_`, a note) that jimic never reads
can change freely. Dates are ISO text parsed with ASCII-only patterns. Nothing here reads the
clock or a file: the reader (`apex.py`) reads, keeps the last good read of each file and decides
which parts are broken.

The workout of a day comes from `plan.json` by its date (`semanas[].desde`–`hasta`, then
`dias[].fecha`), never from `dia_hoy` nor by counting weeks: the file generated yesterday still
gives today's. A day of a week with `plantilla: true` (APEX's filler, not closed yet) is
provisional. A day outside every week is unknown: the next block is not published yet.

The snapshot is what the model sees (never a whole file) and it holds personal data, so its
`repr` hides the workouts, goals, biometrics and the planned titles: logging a snapshot must not
leak them. Haiku sees the title and the provisional mark; only the agent (Sonnet) sees the detail
of the day (`AGENT_ONLY`).
"""

import math
import re
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, PlainValidator, TypeAdapter, ValidationError
from pydantic_core import PydanticCustomError

DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
LOCAL_TIME = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})[T ]([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?"
)
RECENT_DAYS = 7
"""The window of the recent workouts and of the biometric average: today and the 6 days before."""
IN_PROGRESS = "en curso"
"""The value of `estado` of the goals that count: it is what APEX writes."""
PARTS = ("manifiesto", "plan", "ejecutado", "objetivos", "biometria")
"""The files jimic reads, in the order of the log and of `broken_parts`."""
CORE = ("plan", "ejecutado", "objetivos")
"""The snapshot is available if one of these can be used; their order picks the code of an
unavailable APEX (the first broken one). The manifest or the biometrics alone are no APEX."""
AGENT_ONLY = frozenset({"planned_today_detail"})
"""Fields of the snapshot that Haiku does not get (AP-4): the heartbeat leaves them out."""


def file_name(part: str) -> str:
    return f"{part}.json"


def _parse_date(value: object) -> date:
    match = DATE.fullmatch(value) if isinstance(value, str) else None
    try:
        if match is not None:
            return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        pass
    raise PydanticCustomError("date_format", "date must be YYYY-MM-DD")


def _parse_local_time(value: object) -> datetime:
    """ISO local time with no zone (`AAAA-MM-DDTHH:MM:SS[.ffffff]`): it is read in the zone of
    the settings later. A time with a zone is another meaning, so it breaks the contract."""
    match = LOCAL_TIME.fullmatch(value) if isinstance(value, str) else None
    try:
        if match is not None:
            year, month, day, hour, minute, second = (int(part) for part in match.groups()[:6])
            micro = int((match[7] or "").ljust(6, "0"))
            return datetime(year, month, day, hour, minute, second, micro)
    except ValueError:
        pass
    raise PydanticCustomError("time_format", "time must be ISO local, without a zone")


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
LocalTime = Annotated[datetime, PlainValidator(_parse_local_time)]
Number = Annotated[float, PlainValidator(_parse_number)]


class _Used(BaseModel):
    """Strict about what is declared and blind to the rest of the object."""

    model_config = ConfigDict(strict=True, extra="ignore", frozen=True)


# --- manifiesto.json -----------------------------------------------------------------------


class FileEntry(_Used):
    sha256: str


class Manifest(_Used):
    generado: LocalTime
    ficheros: dict[str, FileEntry]

    def sha256(self, part: str) -> str | None:
        """The hash APEX gives for `part`, by its file name (or its bare name)."""
        entry = self.ficheros.get(file_name(part)) or self.ficheros.get(part)
        return entry.sha256 if entry is not None else None


# --- plan.json -----------------------------------------------------------------------------


class Exercise(_Used):
    nombre: str


class Block(_Used):
    nombre: str
    ejercicios: list[Exercise]


class Day(_Used):
    fecha: ApexDate
    titulo: str
    es_fuerza: bool | None = None
    """`None` when missing: unknown, never «not strength»."""
    foco: str | None = None
    """Missing in the filler days (`plantilla`) of the real API."""
    bloques: list[Block] | None = None
    """`null` in a filler week. `es_fuerza`, `foco` and `bloques` are optional so that a day of a
    type jimic does not know, with fewer fields, does not break the file."""


class Week(_Used):
    desde: ApexDate
    hasta: ApexDate
    plantilla: bool
    dias: list[Day]

    def holds(self, day: date) -> bool:
        return self.desde <= day <= self.hasta


class PlanFile(_Used):
    semanas: list[Week]
    # APEX's own description of today; only whether it is null matters (a half-written file),
    # so its shape is not part of what jimic uses.
    dia_hoy: Any = None

    def in_progress(self, today: date) -> bool:
        """Half written (contract rule 5): `dia_hoy` is null while today is in one of its weeks.
        Between blocks (today in no week) a null `dia_hoy` is normal, not half written."""
        return self.dia_hoy is None and any(week.holds(today) for week in self.semanas)


# --- ejecutado.json, objetivos.json, biometria.json ----------------------------------------


class Session(_Used):
    fecha: ApexDate
    tipo: str
    nombre: str
    duracion_min: Number


class Executed(_Used):
    sesiones: list[Session]


class Goal(_Used):
    id: str
    nombre: str
    descripcion: str
    meta: str
    prioridad: int
    estado: str


class Goals(_Used):
    objetivos: list[Goal]


class Reading(_Used):
    fecha: ApexDate
    valor: Number


class Biometrics(_Used):
    series: dict[str, list[Reading]]


class ApexData(_Used):
    """The parts jimic uses. `None` is a part that cannot be used (the reader fills them);
    through `model_validate`, the whole contract, they are all required."""

    manifiesto: Manifest | None
    plan: PlanFile | None
    ejecutado: Executed | None
    objetivos: Goals | None
    biometria: Biometrics | None


type Part = Manifest | PlanFile | Executed | Goals | Biometrics

_ADAPTERS: dict[str, TypeAdapter] = {
    "manifiesto": TypeAdapter(Manifest),
    "plan": TypeAdapter(PlanFile),
    "ejecutado": TypeAdapter(Executed),
    "objetivos": TypeAdapter(Goals),
    "biometria": TypeAdapter(Biometrics),
}


def parse_part(part: str, document: object) -> Part | str:
    """One file of the API: its model, or a code. `in_progress` is a `plan.json` with an `error`
    (APEX failed while writing it); `invalid_format`, anything that breaks the contract. The
    other half-written case depends on the day (`PlanFile.in_progress`)."""
    if part == "plan" and isinstance(document, dict) and document.get("error") is not None:
        return "in_progress"
    try:
        return _ADAPTERS[part].validate_python(document, strict=True)
    except ValidationError:
        return "invalid_format"


# --- The snapshot --------------------------------------------------------------------------


class TodayWorkout(StrEnum):
    """Whether Pedro trained today, as far as APEX knows. APEX only confirms (AP-3): without a
    session of today it is pending, never «did not train»."""

    TRAINED = "trained"
    PENDING_SYNC = "pending_sync"
    """No session of today in `ejecutado.json`: APEX syncs at night; it says nothing yet."""
    UNKNOWN = "unknown"
    """`ejecutado.json` cannot be used."""


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True)


class RecentWorkout(_Out):
    day: date
    type: str
    name: str
    duration_min: float


class ActiveGoal(_Out):
    id: str
    name: str
    description: str
    target: str
    priority: int
    status: str


class BiometricSummary(_Out):
    last_date: date
    last_value: float
    average_7d: float | None
    """The mean of the readings in the last 7 days; `None` if there are none."""


class PlannedBlock(_Out):
    name: str
    exercises: list[str]


class PlannedDetail(_Out):
    """What the agent sees of a planned day besides its title (AP-4): never the technical sheet
    (`setup`, `ejecucion`, `errores`) nor the prescription."""

    strength: bool | None = None
    """`None` when APEX does not say it."""
    focus: str | None = None
    blocks: list[PlannedBlock] | None = None
    """`None` in a filler week."""

    @classmethod
    def of(cls, day: Day) -> PlannedDetail:
        blocks = None
        if day.bloques is not None:
            blocks = [
                PlannedBlock(name=b.nombre, exercises=[e.nombre for e in b.ejercicios])
                for b in day.bloques
            ]
        return cls(strength=day.es_fuerza, focus=day.foco, blocks=blocks)

    def to_text(self) -> str:
        """`fuerza; foco: …; Bloque A: Ejercicio 1, Ejercicio 2` for the close summary."""
        parts = []
        if self.strength is not None:
            parts.append("fuerza" if self.strength else "no es de fuerza")
        if self.focus:
            parts.append(f"foco: {self.focus}")
        for block in self.blocks or []:
            parts.append(f"{block.name}: {', '.join(block.exercises)}")
        return "; ".join(parts)


class ApexSnapshot(_Out):
    """What jimic knows today from APEX. When `available` is false only the reason is set."""

    available: bool
    unavailable_reason: str | None = None
    """A code (`file_missing:plan`, `invalid_format:objetivos`...), never part of the content."""
    last_sync: datetime | None = None
    """When APEX generated the API (`manifiesto.generado`), in the zone of the settings."""
    planned_today: str | None = Field(default=None, repr=False)
    """The title of today's workout; `None` with no workout today, or unknown."""
    planned_today_provisional: bool | None = None
    """`True` when today is in a filler week (AP-2): expected, not closed. Never `False`: as
    `None`, the JSON for the model leaves it out."""
    planned_today_unknown: bool | None = None
    """`True` when today is in no week of the plan, or the plan cannot be used (fix #60)."""
    planned_today_detail: PlannedDetail | None = Field(default=None, repr=False)
    """Strength, focus and exercises by block: for the agent only (`AGENT_ONLY`)."""
    planned_tomorrow: str | None = Field(default=None, exclude=True, repr=False)
    """Tomorrow's workout, for the close (task 1.16): for the code only, never in the JSON."""
    planned_tomorrow_provisional: bool = Field(default=False, exclude=True)
    planned_tomorrow_unknown: bool = Field(default=False, exclude=True)
    planned_tomorrow_detail: PlannedDetail | None = Field(default=None, exclude=True, repr=False)
    broken_parts: tuple[str, ...] = Field(default=(), exclude=True)
    """The files that are broken (`PARTS` order), for the notice of the heartbeat."""
    today_workout: TodayWorkout | None = None
    recent_workouts: list[RecentWorkout] = Field(default_factory=list, repr=False)
    goals: list[ActiveGoal] = Field(default_factory=list, repr=False)
    biometrics: dict[str, BiometricSummary] = Field(default_factory=dict, repr=False)

    @classmethod
    def unavailable(cls, reason: str) -> ApexSnapshot:
        return cls(available=False, unavailable_reason=reason)

    def to_json(self) -> str:
        """The compact JSON the agent gets (no empty fields)."""
        return self.model_dump_json(exclude_none=True)


class _Planned:
    """The workout of a day: `known` false is unknown; `day` `None` with `known` is no workout."""

    def __init__(self, known: bool, day: Day | None = None, provisional: bool = False) -> None:
        self.known = known
        self.day = day
        self.provisional = provisional


def planned_on(plan: PlanFile | None, day: date) -> _Planned:
    """The workout of `day` by its date: the first week that holds it, then its first day with
    that date. In a filler week, provisional (also «no workout»). In no week, unknown."""
    if plan is None:
        return _Planned(False)
    for week in plan.semanas:
        if week.holds(day):
            found = next((d for d in week.dias if d.fecha == day), None)
            return _Planned(True, found, week.plantilla)
    return _Planned(False)


def build_snapshot(
    data: ApexData, now: datetime, timezone: ZoneInfo, broken: tuple[str, ...] = ()
) -> ApexSnapshot:
    """The snapshot of the day of `now` (aware), in `timezone`; `broken`, the broken parts."""
    today = now.astimezone(timezone).date()
    first_day = today - timedelta(days=RECENT_DAYS - 1)
    manifest = data.manifiesto
    last_sync = manifest.generado.replace(tzinfo=timezone) if manifest is not None else None
    sessions = data.ejecutado.sesiones if data.ejecutado is not None else None

    planned = planned_on(data.plan, today)
    tomorrow = planned_on(data.plan, today + timedelta(days=1))

    if sessions is None:
        today_workout = TodayWorkout.UNKNOWN
    elif any(session.fecha == today for session in sessions):
        today_workout = TodayWorkout.TRAINED
    else:
        today_workout = TodayWorkout.PENDING_SYNC

    recent = sorted(
        (s for s in sessions or [] if first_day <= s.fecha <= today), key=lambda s: s.fecha
    )
    goals = sorted(
        (
            g
            for g in (data.objetivos.objetivos if data.objetivos else [])
            if g.estado == IN_PROGRESS
        ),
        key=lambda g: g.prioridad,
    )

    biometrics = {}
    for name, readings in (data.biometria.series if data.biometria else {}).items():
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
        planned_today=planned.day.titulo if planned.day else None,
        planned_today_provisional=True if planned.known and planned.provisional else None,
        planned_today_unknown=None if planned.known else True,
        planned_today_detail=PlannedDetail.of(planned.day) if planned.day else None,
        planned_tomorrow=tomorrow.day.titulo if tomorrow.day else None,
        planned_tomorrow_provisional=tomorrow.known and tomorrow.provisional,
        planned_tomorrow_unknown=not tomorrow.known,
        planned_tomorrow_detail=PlannedDetail.of(tomorrow.day) if tomorrow.day else None,
        broken_parts=broken,
        today_workout=today_workout,
        recent_workouts=[
            RecentWorkout(day=s.fecha, type=s.tipo, name=s.nombre, duration_min=s.duracion_min)
            for s in recent
        ],
        goals=[
            ActiveGoal(
                id=g.id,
                name=g.nombre,
                description=g.descripcion,
                target=g.meta,
                priority=g.prioridad,
                status=g.estado,
            )
            for g in goals
        ],
        biometrics=biometrics,
    )
