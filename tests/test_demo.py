"""`jimic telegram demo`: se niega fuera de `dev`, manda el plan inventado y no crea nada."""

import asyncio
import os
import signal
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import VALID_ENV, FixedClock, write_env

import jimic.cli
import jimic.service
from jimic.channel import demo
from jimic.channel.message import InteractiveMessage, Item, render
from jimic.channel.taps import Answer, Followup
from jimic.config import Settings, load_settings
from jimic.logs import LOG_FILE
from jimic.memory.database import open_database
from jimic.paths import resolve_paths

NOW = datetime(2026, 11, 21, 19, 0, tzinfo=ZoneInfo("Europe/Madrid"))
DEV_ENV = {**VALID_ENV, "ENTORNO": "dev", "PROYECTO_PRUEBAS_TODOIST": "proyecto-pruebas-123"}


class RecordingChannel:
    """Stands in for `TelegramChannel`: on `start` it calls `on_started` with itself, and it
    records what the demo sends."""

    def __init__(self, handlers, on_started) -> None:
        self.handlers = handlers
        self.on_started = on_started
        self.sent: list[tuple[str, InteractiveMessage, datetime]] = []
        self.stopped = False

    async def start(self) -> None:
        await self.on_started(self)

    async def stop(self) -> None:
        self.stopped = True

    async def send(self, kind, message, expires_at) -> int:
        self.sent.append((kind, message, expires_at))
        return 1


@pytest.fixture
def built(monkeypatch):
    """Replace `build_channel` in the demo; list every channel it builds."""
    channels: list[RecordingChannel] = []

    def fake_build(settings, conn, clock, handlers=None, on_started=None):
        channel = RecordingChannel(handlers, on_started)
        channels.append(channel)
        return channel

    monkeypatch.setattr(demo, "build_channel", fake_build)
    return channels


def use_env(monkeypatch, values, environment):
    monkeypatch.setenv("JIMIC_ENTORNO", environment)
    write_env(values)


def test_la_demo_se_niega_con_prod_antes_de_leer_el_env_o_construir_nada(built):
    """Pilla una demo permitida en `prod`. No hay `.env`: si leyera la configuración antes de
    comprobar el entorno, el error sería otro (falta el fichero), no el de la demo."""
    paths = resolve_paths(os.environ)
    assert paths.environment == "prod"
    with pytest.raises(demo.DemoError, match=r"solo corre con ENTORNO=dev.*prod"):
        demo.run(os.environ)
    assert built == []
    assert not paths.data_dir.exists()


def test_la_demo_se_niega_aunque_el_env_diga_dev_si_la_copia_es_prod(built):
    """El entorno lo elige `JIMIC_ENTORNO` (donde está la copia), no lo que diga un `.env`."""
    write_env(DEV_ENV)
    with pytest.raises(demo.DemoError):
        demo.run(os.environ)
    assert built == []


def test_la_cli_se_niega_con_prod_saliendo_con_2_y_un_mensaje_claro(built, capsys):
    assert jimic.cli.main(["telegram", "demo"]) == 2
    assert capsys.readouterr().err == (
        "jimic: la demo solo corre con ENTORNO=dev, y esta copia es prod:"
        " lánzala con JIMIC_ENTORNO=dev\n"
    )
    assert built == []


def demo_settings():
    return Settings.model_validate(DEV_ENV)


def test_la_demo_ensena_una_propuesta_con_sus_filas_y_la_global_bajo_una_respuesta():
    """La forma que Pedro verá en el móvil (la captura de la 1.11): las etiquetas del formato
    del plan, la fila global sin el borrado y el texto de la respuesta encima."""
    _, (kind, proposal), (undo_kind, undo), *_ = demo.demo_messages(demo_settings())
    assert (kind, undo_kind) == ("plan", "undo")
    view = render(proposal, approval_id=1)
    assert [[b.label for b in row] for row in view.keyboard] == [
        ["1 ✅", "1 ✏️", "1 ⏭"],
        ["2 🔄 A las 9:50", "2 🆗 Déjalo"],
        ["3 🗑️ Bórrala", "3 🆗 Déjala"],
        ["✅ Créalo todo", "⏭ Nada"],
    ]
    assert view.text.startswith(f"{demo.ANSWER}\n\n<b>Te propongo</b>")
    assert [[b.label for b in row] for row in render(undo, 2).keyboard] == [["1 ↩️ Deshacer"]]


@pytest.mark.parametrize(
    ("index", "option", "result"),
    [
        (0, "ok", "✓ creada"),
        (0, "no", "⏭ descartada"),
        (1, "ok", "✓ movida"),
        (2, "del", "✓ borrada"),
    ],
)
def test_los_toques_de_la_demo_solo_marcan_el_resultado(index, option, result):
    _, (_, proposal), *_ = demo.demo_messages(demo_settings())
    assert asyncio.run(demo.demo_plan(proposal.items[index], option, 1)) == result


def test_la_demo_ensena_un_cambio_con_guardar_y_un_deshacer():
    """La captura de la 1.12: el antes y el después con [Guardar] [Cambiar] [No], la idea con
    [📝 Apuntar], y `/deshacer` con un cambio y un borrado."""
    *_, (memory_kind, memory), (list_kind, undo_list), _, _, _ = demo.demo_messages(demo_settings())
    assert (memory_kind, list_kind) == ("memory", "undo_list")
    view = render(memory, 3)
    assert view.text.startswith(demo.MEMORY_ANSWER)
    assert "Antes: quiet_hours: {from: &quot;23:00&quot;" not in view.text  # sin `quote`
    assert 'Después: quiet_hours: {from: "23:00", to: "08:00"}' in view.text
    assert [[b.label for b in row] for row in view.keyboard] == [
        ["1 💾 Guardar", "1 ✏️ Cambiar", "1 ✖️ No"],
        ["2 📝 Apuntar", "2 ✖️ No"],
    ]
    assert [[b.label for b in row] for row in render(undo_list, 4).keyboard] == [
        ["1 ↩️ Deshacer"],
        ["2 ↩️ Deshacer"],
    ]


def test_la_demo_ensena_un_paso_de_la_puesta_en_marcha_con_guardar():
    """La captura de la 1.13: las comidas de la rutina, con el antes y el después y [Guardar]."""
    _, _, _, (kind, onboarding), *_ = demo.demo_messages(demo_settings())
    assert kind == "memory"
    view = render(onboarding, 3)
    assert view.text.startswith(demo.ONBOARDING_ANSWER)
    assert "📝 <code>rutina.md</code> · cambiar" in view.text
    assert "Antes: ## Comidas" in view.text
    assert [[b.label for b in row] for row in view.keyboard] == [
        ["1 💾 Guardar", "1 ✏️ Cambiar", "1 ✖️ No"]
    ]


@pytest.mark.parametrize(
    ("option", "result"),
    [("save", "💾 guardado"), ("edit", "✏️ dime cómo lo quieres"), ("no", "✖️ descartado")],
)
def test_los_toques_de_memoria_de_la_demo_solo_marcan_el_resultado(option, result):
    *_, (_, memory), _, _, _, _ = demo.demo_messages(demo_settings())
    assert asyncio.run(demo.demo_memory(memory.items[0], option, 1)) == result


def test_con_dev_la_demo_arranca_el_canal_manda_el_plan_y_para_con_sigterm(
    monkeypatch, built, capsys
):
    """De punta a punta con el servicio de verdad y el canal doble: el plan sale cuando el canal
    ya escucha, caduca a la hora, y Ctrl+C (SIGTERM) lo para limpio."""
    use_env(monkeypatch, DEV_ENV, "dev")
    paths = resolve_paths(os.environ)
    log_file = paths.logs_dir / LOG_FILE

    def stop_when_sent():
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if built and built[0].sent:
                break
            time.sleep(0.05)
        signal.raise_signal(signal.SIGTERM)

    previous = signal.signal(signal.SIGTERM, lambda signum, frame: pytest.fail("sin manejador"))
    stopper = threading.Thread(target=stop_when_sent)
    stopper.start()
    try:
        demo.run(os.environ)
    finally:
        stopper.join()
        signal.signal(signal.SIGTERM, previous)
    (channel,) = built
    (kind, message, expires_at), *rest = channel.sent
    assert [kind, *(sent[0] for sent in rest)] == [
        "plan",
        "plan",
        "undo",
        "memory",
        "memory",
        "undo_list",
        "key_task",
        "key_task",
        "close",
    ]
    assert message == demo.demo_messages(demo_settings())[0][1]
    assert channel.stopped
    assert list(channel.handlers) == ["plan", "undo", "memory", "undo_list", "key_task", "close"]
    # `expires_at` viene del reloj del sistema: una hora después de enviar, con holgura.
    assert (
        timedelta(minutes=59) < expires_at - datetime.now(expires_at.tzinfo) <= timedelta(hours=1)
    )
    assert "stopped at" in log_file.read_text()


def test_la_factoria_de_la_demo_pasa_su_manejador_y_envia_el_plan_al_empezar(monkeypatch, built):
    """Sin servicio: la factoría construye el canal con el manejador de la demo y su `on_started`
    envía el plan con la caducidad de una hora desde el reloj inyectado."""
    use_env(monkeypatch, DEV_ENV, "dev")
    settings = load_settings(resolve_paths(os.environ))
    conn = open_database(resolve_paths(os.environ).database)
    try:
        channel = demo.demo_factory(settings, FixedClock(NOW))(conn)
    finally:
        conn.close()
    assert channel is built[0]
    asyncio.run(channel.start())
    assert built[0].sent == [
        (kind, message, NOW + timedelta(hours=1)) for kind, message in demo.demo_messages(settings)
    ]
    assert isinstance(built[0].sent[0][1].items[0], Item)


def test_la_demo_ensena_el_plan_del_dia_pintado_con_sus_botones():
    """La captura de la 1.14: el plan como lo pinta el código, con [✏️] al crear y la fila
    global del plan; [✏️] solo marca su pregunta."""
    (kind, plan), *_ = demo.demo_messages(demo_settings())
    assert kind == "plan" and plan.style == "plan"
    view = render(plan, 1)
    assert view.text.startswith("¡Pedro! Lunes de empuje")
    assert "🍽️ 14:00 Comida" in view.text and "🤖 15:30 Trabajo en el proyecto" in view.text
    assert [b.label for b in view.keyboard[0]] == ["1 ✅", "1 ✏️", "1 ⏭"]
    assert [b.label for b in view.keyboard[-1]] == ["✅ Créalo todo", "⏭ Hoy sin plan"]
    assert asyncio.run(demo.demo_plan(plan.items[0], "edit", 1)) == "✏️ ¿cómo la quieres?"


def test_los_avisos_de_tareas_clave_de_la_demo_llevan_sus_botones():
    """Tarea 1.15: uno solo, y dos en un mensaje con un aviso, cada botón con su icono."""
    *_, (one_kind, one), (two_kind, two), _ = demo.demo_messages(demo_settings())
    assert one_kind == two_kind == "key_task"
    one_rows = [[b.label for b in row] for row in render(one, 1).keyboard]
    assert one_rows == [["🏃 Voy ahora", "⏰ Más tarde"], ["✅ Ya entrené", "⏭ Hoy no"]]
    two_rows = [[b.label for b in row] for row in render(two, 2).keyboard]
    assert two_rows[0] == ["🏋️ 🏃 Voy ahora", "🏋️ ⏰ Más tarde"]
    assert two_rows[3] == ["🛒 ✅ Hecho", "🛒 ⏭ Hoy no"]


def test_los_toques_de_la_demo_contestan_como_los_de_verdad():
    item = demo.GYM_ITEM
    going = asyncio.run(demo.key_handler(FixedClock(NOW))(item, "go", 1))
    assert isinstance(going, Answer) and going.reply == "¡Vamos! 💪"
    assert going.then is not None and [o.key for o in going.then.options] == ["done", "skip"]
    skipped = asyncio.run(demo.key_handler(FixedClock(NOW))(item, "skip", 1))
    assert isinstance(skipped, Answer) and isinstance(skipped.reply, Followup)
    assert skipped.reply.message.body == "Vale, hoy nada de gimnasio. 🛋️"


def test_la_demo_ensena_el_cierre_del_e08_con_sus_filas_la_global_y_la_valoracion():
    """La captura de la 1.16: el cierre como lo pinta el código, inventado."""
    *_, (kind, close) = demo.demo_messages(demo_settings())
    assert kind == "close"
    view = render(close, 1)
    assert view.text.startswith("🌙 Cierre del día, Pedro\n\n✅ Hecho\n🧘 Meditación")
    assert "📈 Por ahora: 3 de 7 del plan" in view.text
    rows = [[b.label for b in row] for row in view.keyboard]
    assert rows[0] == ["1", "2", "3", "4", "5"]
    assert rows[1] == ["1 ✅ Hecha", "1 🗣️ La haré", "1 ➡️ Mañana"]
    assert rows[-1] == ["➡️ Todo lo pendiente a mañana"]


def test_los_toques_del_cierre_de_la_demo_no_tocan_nada_y_la_global_deja_un_deshacer():
    *_, (_, close) = demo.demo_messages(demo_settings())
    handler = demo.close_handler(FixedClock(NOW))
    assert asyncio.run(handler(close.items[1], "will", 1)) == "🗣️ la harás"
    assert asyncio.run(handler(close.items[-1], "r4", 1)) == "⭐ 4"
    moved = asyncio.run(handler(close.items[2], "tmrw", 1))
    assert isinstance(moved, Answer) and moved.result == "➡️ mañana 19:00"
    assert isinstance(moved.reply, Followup) and moved.reply.join is not None
    joined = moved.reply.join([moved.reply, moved.reply])
    assert joined.message.items[0].title == "➡️ 2 tareas a mañana"
