"""El lector de la API de APEX: solo lectura, caché por fichero, la hora de tolerancia, fallos que
no paran el servicio y logs sin contenido."""

import io
import json
import logging
import os
from pathlib import Path

import pytest
from apex_data import (
    MADRID,
    SECRET_EXERCISE,
    SECRET_VALUE,
    SECRET_WORKOUT,
    FixedApexReader,
    invented,
    invented_with_secrets,
    madrid,
    write_api,
    write_part,
)
from conftest import FixedClock

from jimic.tools import apex
from jimic.tools.apex import ApexReader, LocalApexReader
from jimic.tools.apex_schema import PARTS, ApexSnapshot, TodayWorkout

LOGGER = "jimic.tools.apex"


@pytest.fixture
def folder(tmp_path) -> Path:
    return write_api(tmp_path / "api" / "v1", invented())


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(madrid("2030-01-07 09:00"))


def make_reader(path: Path, clock: FixedClock) -> LocalApexReader:
    return LocalApexReader(path, clock, MADRID)


def public_members(cls: type) -> set[str]:
    return {name for name in dir(cls) if not name.startswith("_")}


def warnings(caplog) -> list[str]:
    return [
        r.getMessage() for r in caplog.records if r.name == LOGGER and r.levelno == logging.WARNING
    ]


@pytest.fixture
def opened(monkeypatch) -> list[tuple[str, str]]:
    """The files the reader opens, by name, with their mode."""
    calls: list[tuple[str, str]] = []
    real_open = io.open

    def spy(file, mode="r", *args, **kwargs):
        calls.append((Path(file).name, mode))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(io, "open", spy)
    return calls


# --- Solo lectura ----------------------------------------------------------------------------


def test_el_lector_no_tiene_ninguna_funcion_que_escriba():
    """Pilla un método de escritura en la interfaz o en el lector local (H1-10)."""
    assert public_members(ApexReader) == {"read_today"}
    assert public_members(LocalApexReader) == {"read_today"}
    assert public_members(FixedApexReader) == {"read_today"}


def test_el_lector_local_cumple_la_interfaz(folder, clock):
    reader: ApexReader = make_reader(folder, clock)
    assert reader.read_today().available


def test_los_ficheros_solo_se_abren_en_lectura_tambien_al_fallar(folder, clock, opened):
    """Pilla una apertura con `r+`, `w` o `a`, en el camino bueno y en los de fallo."""
    (folder / "objetivos.json").write_text("{")
    (folder / "biometria.json").unlink()
    opened.clear()
    make_reader(folder, clock).read_today()
    assert {mode for _name, mode in opened} == {"rb"}
    assert sorted(name for name, _mode in opened) == [
        "ejecutado.json",
        "manifiesto.json",
        "objetivos.json",
        "plan.json",
    ]  # el que no existe no llega a abrirse


def test_con_los_ficheros_y_su_carpeta_de_solo_lectura_todo_sigue_funcionando(folder, clock):
    """Pilla un fichero temporal, un `touch` o un reescrito: contenido, hora y carpeta intactos."""
    files = sorted(folder.iterdir())
    before = [(f.read_bytes(), f.stat().st_mtime_ns) for f in files], sorted(os.listdir(folder))
    for f in files:
        f.chmod(0o444)
    folder.chmod(0o555)
    try:
        reader = make_reader(folder, clock)
        snapshots = {reader.read_today().model_dump_json() for _ in range(300)}
    finally:
        folder.chmod(0o755)
        for f in files:
            f.chmod(0o644)
    assert len(snapshots) == 1
    assert next(iter(snapshots)).count('"available":true') == 1
    after = [(f.read_bytes(), f.stat().st_mtime_ns) for f in files], sorted(os.listdir(folder))
    assert after == before


def test_el_doble_de_datos_fijos_devuelve_la_foto_que_se_le_da():
    fixed = ApexSnapshot.unavailable("file_missing:plan")
    assert FixedApexReader(fixed).read_today() is fixed
    assert FixedApexReader().read_today().available


# --- La foto desde los ficheros --------------------------------------------------------------


def test_lee_el_entreno_de_hoy_lo_hecho_los_objetivos_y_la_biometria(folder, clock):
    """Valores a mano: lunes 2030-01-07, API generada el domingo a las 22:14, sin sesión hoy."""
    snapshot = make_reader(folder, clock).read_today()
    assert snapshot.available
    assert snapshot.broken_parts == ()
    assert (snapshot.planned_today, snapshot.planned_tomorrow) == ("Empuje · fuerza", "Movilidad")
    assert snapshot.today_workout is TodayWorkout.PENDING_SYNC
    assert snapshot.last_sync == madrid("2030-01-06 22:14:05")
    assert [w.name for w in snapshot.recent_workouts] == ["Pierna A"]
    assert [g.id for g in snapshot.goals] == ["obj_fuerza", "obj_pasos"]
    assert set(snapshot.biometrics) == {"sueno_horas", "peso"}


def test_un_fichero_con_bom_se_lee(folder, clock):
    path = folder / "plan.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(invented()["plan"]).encode())
    snapshot = make_reader(folder, clock).read_today()
    assert (snapshot.planned_today, snapshot.broken_parts) == ("Empuje · fuerza", ())


def test_la_foto_se_recalcula_con_la_hora_sin_releer_los_ficheros(folder, clock, opened):
    """Pasada la medianoche, hoy es el martes 8 con el mismo `plan.json`."""
    reader = make_reader(folder, clock)
    reader.read_today()
    opened.clear()
    clock.moment = madrid("2030-01-08 00:05")
    snapshot = reader.read_today()
    assert opened == []
    assert (snapshot.planned_today, snapshot.planned_tomorrow) == ("Movilidad", "Tracción · fuerza")


# --- La caché --------------------------------------------------------------------------------


def rewrite(path: Path, old: str, new: str, *, keep_mtime: bool = True) -> None:
    """Change the text of the file; with `keep_mtime`, its time stays as it was."""
    before = path.stat()
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    if keep_mtime:
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))


def test_sin_cambios_en_el_manifiesto_ni_en_los_ficheros_no_se_relee_nada(folder, clock, opened):
    reader = make_reader(folder, clock)
    reader.read_today()
    assert len(opened) == len(PARTS)
    opened.clear()
    for _ in range(3):
        reader.read_today()
    assert opened == []


def test_un_fichero_cambiado_con_la_misma_hora_tamano_y_hash_no_se_relee(folder, clock):
    reader = make_reader(folder, clock)
    assert reader.read_today().planned_today == "Empuje · fuerza"
    rewrite(folder / "plan.json", "Empuje · fuerza", "Empuje · FUERZA")
    assert reader.read_today().planned_today == "Empuje · fuerza"


def test_si_el_manifiesto_cambia_el_hash_se_relee_aunque_el_fichero_conserve_hora_y_tamano(
    folder, clock
):
    """Pilla la caché solo por `mtime` y tamaño (versión 7; pendiente 4 de la 1.6)."""
    reader = make_reader(folder, clock)
    reader.read_today()
    rewrite(folder / "plan.json", "Empuje · fuerza", "Empuje · FUERZA")
    rewrite(folder / "manifiesto.json", "inventado-plan-1", "inventado-plan-2", keep_mtime=False)
    assert reader.read_today().planned_today == "Empuje · FUERZA"


def test_si_cambia_el_tamano_o_la_hora_del_fichero_se_relee_antes_que_el_manifiesto(folder, clock):
    """Drive no sincroniza en orden: el fichero nuevo puede llegar antes que su manifiesto."""
    reader = make_reader(folder, clock)
    reader.read_today()
    rewrite(folder / "plan.json", "Empuje · fuerza", "Empuje · fuerza y más")
    assert reader.read_today().planned_today == "Empuje · fuerza y más"
    rewrite(folder / "plan.json", "y más", "y MÁS", keep_mtime=False)
    path = folder / "plan.json"
    os.utime(path, ns=(0, path.stat().st_mtime_ns + 1_000_000_000))
    assert reader.read_today().planned_today == "Empuje · fuerza y MÁS"


def test_el_fichero_roto_tambien_se_cachea(folder, clock, opened):
    (folder / "objetivos.json").write_text("{{{{")
    reader = make_reader(folder, clock)
    reader.read_today()
    opened.clear()
    reader.read_today()
    assert opened == []


# --- Cada fichero roto apaga solo lo suyo ----------------------------------------------------


BROKEN = [
    ("manifiesto", b"{", "invalid_json"),
    ("plan", b'{"semanas": 5, "dia_hoy": {}}', "invalid_format"),
    ("ejecutado", None, "file_missing"),
    ("objetivos", b'{"objetivos": [{"id": 1}]}', "invalid_format"),
    ("biometria", b"[" * 200_000, "invalid_json"),
]


def break_part(folder: Path, part: str, content: bytes | None) -> None:
    path = folder / f"{part}.json"
    if content is None:
        path.unlink()
    else:
        path.write_bytes(content)


@pytest.mark.parametrize(("part", "content", "code"), BROKEN)
def test_un_fichero_roto_o_ausente_apaga_solo_lo_suyo_y_lo_avisa_una_vez(
    folder, clock, caplog, part, content, code
):
    """Sin lectura buena previa la parte está rota al momento; el log la nombra una vez, con su
    código, sin contenido."""
    break_part(folder, part, content)
    reader = make_reader(folder, clock)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        snapshot = reader.read_today()
        reader.read_today()
    assert snapshot.available
    assert snapshot.broken_parts == (part,)
    assert warnings(caplog) == [f"APEX part unavailable ({code}:{part})"]

    expected = {
        "last_sync": madrid("2030-01-06 22:14:05"),
        "today_workout": TodayWorkout.PENDING_SYNC,
        "planned_today": "Empuje · fuerza",
        "unknown": None,
        "workouts": ["Pierna A"],
        "goals": ["obj_fuerza", "obj_pasos"],
        "biometrics": {"sueno_horas", "peso"},
    }
    if part == "manifiesto":
        expected["last_sync"] = None
    elif part == "plan":
        expected |= {"planned_today": None, "unknown": True}
    elif part == "ejecutado":
        expected |= {"today_workout": TodayWorkout.UNKNOWN, "workouts": []}
    elif part == "objetivos":
        expected["goals"] = []
    else:
        expected["biometrics"] = set()
    assert {
        "last_sync": snapshot.last_sync,
        "today_workout": snapshot.today_workout,
        "planned_today": snapshot.planned_today,
        "unknown": snapshot.planned_today_unknown,
        "workouts": [w.name for w in snapshot.recent_workouts],
        "goals": [g.id for g in snapshot.goals],
        "biometrics": set(snapshot.biometrics),
    } == expected


def test_varias_partes_rotas_salen_en_el_orden_de_los_ficheros(folder, clock):
    for part in ("biometria", "manifiesto", "objetivos"):
        break_part(folder, part, b"{")
    assert make_reader(folder, clock).read_today().broken_parts == (
        "manifiesto",
        "objetivos",
        "biometria",
    )


@pytest.mark.parametrize(
    ("broken", "reason"),
    [
        ({"plan": None, "ejecutado": None, "objetivos": None}, "file_missing:plan"),
        ({"plan": b"{", "ejecutado": None, "objetivos": b"[]"}, "invalid_json:plan"),
        ({"plan": b'{"error": "x"}', "ejecutado": b"{", "objetivos": None}, "in_progress:plan"),
    ],
)
def test_sin_plan_ejecutado_ni_objetivos_apex_no_esta_disponible_con_el_codigo_del_plan(
    folder, clock, broken, reason
):
    """El primero roto en el orden plan, ejecutado, objetivos; el manifiesto y la biometría
    solos no son APEX."""
    for part, content in broken.items():
        break_part(folder, part, content)
    assert make_reader(folder, clock).read_today() == ApexSnapshot.unavailable(reason)


def test_una_carpeta_mal_configurada_da_el_fichero_del_plan_ausente(tmp_path, clock):
    snapshot = make_reader(tmp_path / "no_existe", clock).read_today()
    assert snapshot == ApexSnapshot.unavailable("file_missing:plan")


def test_un_fichero_que_se_arregla_y_se_vuelve_a_romper_avisa_otra_vez(folder, clock, caplog):
    reader = make_reader(folder, clock)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        break_part(folder, "objetivos", b"{")
        reader.read_today()
        write_part(folder, "objetivos", invented()["objetivos"])
        assert reader.read_today().broken_parts == ()
        break_part(folder, "objetivos", b"nada")
        reader.read_today()  # el primer fallo visto, a las 9:00
        clock.moment = madrid("2030-01-07 10:00:01")
        reader.read_today()
    assert warnings(caplog) == [
        "APEX part unavailable (invalid_json:objetivos)",
        "APEX part unavailable (invalid_json:objetivos)",
    ]


# --- La hora de tolerancia -------------------------------------------------------------------


def test_un_json_roto_con_lectura_buena_previa_usa_la_ultima_buena_sin_aviso_la_primera_hora(
    folder, clock, caplog
):
    """Pilla la tolerancia solo para `plan.json` (versión 9): Drive reescribe los ficheros enteros
    y se puede leer uno a medio copiar. A la hora justa, sin aviso; pasada, con su código."""
    reader = make_reader(folder, clock)
    reader.read_today()
    break_part(folder, "ejecutado", b'{"sesiones": [')
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        for moment in ("2030-01-07 09:00", "2030-01-07 10:00", "2030-01-07 10:15"):
            clock.moment = madrid(moment)
            snapshot = reader.read_today()
            late = moment == "2030-01-07 10:15"
            assert snapshot.broken_parts == (("ejecutado",) if late else ())
            assert [w.name for w in snapshot.recent_workouts] == ["Pierna A"]  # la última buena
            assert snapshot.today_workout is TodayWorkout.PENDING_SYNC
    assert warnings(caplog) == ["APEX part unavailable (invalid_json:ejecutado)"]


@pytest.mark.parametrize("part", PARTS)
def test_la_tolerancia_vale_para_cada_fichero(folder, clock, part):
    reader = make_reader(folder, clock)
    good = reader.read_today()
    break_part(folder, part, None)
    assert reader.read_today() == good  # el primer fallo visto, a las 9:00
    clock.moment = madrid("2030-01-07 10:00")
    assert reader.read_today() == good
    clock.moment = madrid("2030-01-07 10:00:01")
    assert reader.read_today().broken_parts == (part,)


@pytest.mark.parametrize(
    "half",
    [
        {"error": "APEX se está reiniciando"},
        {"dia_hoy": None},
    ],
)
def test_un_plan_a_medias_usa_la_ultima_lectura_buena_y_solo_avisa_pasada_la_hora(
    folder, clock, caplog, half
):
    """Pilla avisar en la primera lectura a medias (versión 5)."""
    reader = make_reader(folder, clock)
    reader.read_today()
    write_part(folder, "plan", invented()["plan"] | half)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        clock.moment = madrid("2030-01-07 09:30")
        snapshot = reader.read_today()
        assert (snapshot.planned_today, snapshot.broken_parts) == ("Empuje · fuerza", ())
        assert warnings(caplog) == []
        clock.moment = madrid("2030-01-07 10:31")
        snapshot = reader.read_today()
    assert (snapshot.planned_today, snapshot.broken_parts) == ("Empuje · fuerza", ("plan",))
    assert warnings(caplog) == ["APEX part unavailable (in_progress:plan)"]


def test_un_plan_a_medias_sin_lectura_buena_previa_esta_roto_al_momento(folder, clock, caplog):
    """Al arrancar con un plan a medias, hoy y mañana son desconocidos y la parte está rota."""
    write_part(folder, "plan", invented()["plan"] | {"error": "x"})
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        snapshot = make_reader(folder, clock).read_today()
    assert (snapshot.planned_today_unknown, snapshot.planned_tomorrow_unknown) == (True, True)
    assert snapshot.broken_parts == ("plan",)
    assert warnings(caplog) == ["APEX part unavailable (in_progress:plan)"]


def test_dia_hoy_nulo_entre_bloques_no_es_lectura_a_medias_ni_avisa(folder, clock, caplog):
    """Pilla el falso aviso del fix #60 (versión 10): hoy, lunes 21, fuera de todas las semanas."""
    write_part(folder, "plan", invented()["plan"] | {"dia_hoy": None})
    clock.moment = madrid("2030-01-21 09:00")
    reader = make_reader(folder, clock)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        snapshot = reader.read_today()
        clock.moment = madrid("2030-01-21 11:00")
        reader.read_today()
    assert (snapshot.planned_today_unknown, snapshot.broken_parts) == (True, ())
    assert warnings(caplog) == []


def test_el_plazo_cuenta_desde_el_primer_fallo_aunque_cambie_de_tipo(folder, clock):
    """A medias a las 9:10, ausente a las 9:40: a las 10:11 está roto con el código del último."""
    reader = make_reader(folder, clock)
    reader.read_today()
    write_part(folder, "plan", invented()["plan"] | {"error": "x"})
    clock.moment = madrid("2030-01-07 09:10")
    reader.read_today()
    break_part(folder, "plan", None)
    clock.moment = madrid("2030-01-07 09:40")
    assert reader.read_today().broken_parts == ()
    clock.moment = madrid("2030-01-07 10:11")
    assert reader.read_today().broken_parts == ("plan",)


def test_una_lectura_buena_reinicia_el_plazo(folder, clock, caplog):
    reader = make_reader(folder, clock)
    reader.read_today()
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        break_part(folder, "objetivos", b"{")
        clock.moment = madrid("2030-01-07 09:10")
        reader.read_today()
        write_part(folder, "objetivos", invented()["objetivos"])
        clock.moment = madrid("2030-01-07 09:50")
        reader.read_today()
        break_part(folder, "objetivos", b"[")
        clock.moment = madrid("2030-01-07 10:30")
        reader.read_today()
        clock.moment = madrid("2030-01-07 11:00")
        assert reader.read_today().broken_parts == ()
    assert warnings(caplog) == []


def test_con_la_ultima_lectura_buena_apex_sigue_disponible_aunque_falten_todos(folder, clock):
    reader = make_reader(folder, clock)
    reader.read_today()
    for part in PARTS:
        break_part(folder, part, None)
    clock.moment = madrid("2030-01-07 09:30")
    snapshot = reader.read_today()
    assert snapshot.available
    assert snapshot.planned_today == "Empuje · fuerza"


# --- Los fallos de E/S no paran el servicio --------------------------------------------------


def test_una_carpeta_en_lugar_del_fichero_no_se_lee(folder, clock):
    (folder / "plan.json").unlink()
    (folder / "plan.json").mkdir()
    assert make_reader(folder, clock).read_today().broken_parts == ("plan",)


def test_una_tuberia_no_se_abre_y_no_bloquea(folder, clock, caplog):
    """Pilla un `open` sobre una FIFO, que se quedaría esperando a un escritor."""
    (folder / "objetivos.json").unlink()
    os.mkfifo(folder / "objetivos.json")
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        make_reader(folder, clock).read_today()
    assert warnings(caplog) == ["APEX part unavailable (file_unreadable:objetivos)"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root lee ficheros sin permiso")
def test_un_fichero_sin_permiso_de_lectura_avisa_y_no_lanza(folder, clock, caplog):
    path = folder / "ejecutado.json"
    path.chmod(0)
    try:
        with caplog.at_level(logging.DEBUG, logger=LOGGER):
            make_reader(folder, clock).read_today()
    finally:
        path.chmod(0o644)
    assert warnings(caplog) == ["APEX part unavailable (file_unreadable:ejecutado)"]


def test_un_enlace_roto_es_un_fichero_ausente(folder, clock, caplog):
    (folder / "plan.json").unlink()
    (folder / "plan.json").symlink_to(folder / "destino_que_no_existe.json")
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        make_reader(folder, clock).read_today()
    assert warnings(caplog) == ["APEX part unavailable (file_missing:plan)"]


def test_un_fichero_mas_grande_que_el_tope_no_se_lee(folder, clock, monkeypatch, caplog):
    """El tope es inclusivo y por fichero: con el tamaño exacto del plan se lee; con uno menos,
    no (y los ficheros más pequeños, sí)."""
    size = (folder / "plan.json").stat().st_size
    monkeypatch.setattr(apex, "MAX_BYTES", size)
    assert make_reader(folder, clock).read_today().broken_parts == ()
    monkeypatch.setattr(apex, "MAX_BYTES", size - 1)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        assert make_reader(folder, clock).read_today().broken_parts == ("plan",)
    assert warnings(caplog) == ["APEX part unavailable (file_too_large:plan)"]


def test_un_error_inesperado_al_construir_la_foto_tampoco_para_el_servicio(
    folder, clock, monkeypatch
):
    def broken(*_args):
        raise ZeroDivisionError

    monkeypatch.setattr(apex, "build_snapshot", broken)
    snapshot = make_reader(folder, clock).read_today()
    assert snapshot == ApexSnapshot.unavailable("unexpected:ZeroDivisionError")


# --- El aviso de APEX no disponible, una vez, y los logs sin contenido -----------------------


def test_el_aviso_de_no_disponible_sale_una_sola_vez_mientras_siga(tmp_path, clock, caplog):
    """Pilla un aviso por cada lectura: el latido leería cada 15 minutos."""
    reader = make_reader(tmp_path, clock)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        for _ in range(5):
            reader.read_today()
    assert warnings(caplog) == ["APEX unavailable (file_missing:plan)"]


def test_tras_una_lectura_buena_apex_no_vuelve_a_estar_no_disponible(tmp_path, clock, caplog):
    """Sin los ficheros, la última lectura buena sigue valiendo (las fechas mandan): pasada la
    hora, avisan las partes rotas, no «APEX no disponible»."""
    folder = tmp_path / "api"
    reader = make_reader(folder, clock)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        reader.read_today()
        write_api(folder, invented())
        assert reader.read_today().available
        for part in PARTS:
            break_part(folder, part, None)
        clock.moment = madrid("2030-01-07 11:00")
        reader.read_today()  # dentro de la hora: la última buena
        clock.moment = madrid("2030-01-07 12:00:01")
        assert reader.read_today().available  # la última buena, con las partes rotas
    assert warnings(caplog) == [
        "APEX unavailable (file_missing:plan)",
        *(f"APEX part unavailable (file_missing:{part})" for part in PARTS),
    ]


def test_un_apex_que_funciona_no_deja_avisos(folder, clock, caplog):
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        make_reader(folder, clock).read_today()
    assert warnings(caplog) == []


def test_ningun_valor_titulo_ni_ejercicio_llega_a_los_logs(tmp_path, clock, caplog):
    """Pilla un log que cuente lo leído (un `repr` de la foto, un motivo con el contenido)."""
    good = write_api(tmp_path / "bueno", invented_with_secrets())
    bad_data = invented_with_secrets()
    bad_data["objetivos"]["objetivos"][0]["prioridad"] = "alta"
    bad = write_api(tmp_path / "malo", bad_data)
    with caplog.at_level(logging.DEBUG):
        snapshot = make_reader(good, clock).read_today()
        logging.getLogger(LOGGER).info("foto: %s %r", snapshot, snapshot)
        assert make_reader(bad, clock).read_today().broken_parts == ("objetivos",)
    assert snapshot.biometrics["sueno_horas"].last_value == SECRET_VALUE  # los datos sí llegan
    assert len(warnings(caplog)) == 1  # y el log no está vacío
    for secret in (SECRET_WORKOUT, str(SECRET_VALUE), SECRET_EXERCISE, "alta"):
        assert secret not in caplog.text


def test_los_logs_no_llevan_la_ruta_de_la_carpeta(tmp_path, clock, caplog):
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        make_reader(tmp_path / "carpeta_de_pedro_zq9", clock).read_today()
    assert warnings(caplog)
    assert "zq9" not in caplog.text
