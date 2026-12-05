"""TeslaWBC web page and REST API under /api/.

Serves the Status, Settings and Setup wizard page on / and a JSON API under
/api/, protected by a device password. Keeps the settings that must be
changeable without a firmware build (device password, MQTT broker and
login, Wall Connector address) in flash.
"""

import gzip
from pathlib import Path

import esphome.codegen as cg
from esphome.components.esp32 import add_idf_component
from esphome.components import (
    binary_sensor,
    button,
    number,
    select,
    sensor,
    socket,
    switch,
    text_sensor,
    web_server_base,
)
import esphome.config_validation as cv
from esphome.const import CONF_ID
from esphome.core import CORE

CODEOWNERS = ["@R3stFu1"]
AUTO_LOAD = ["web_server_base", "json", "sha256"]
DEPENDENCIES = ["network", "ota"]

CONF_MODE = "mode"
CONF_TARGET = "target"
CONF_HEARTBEAT = "heartbeat"
CONF_WALLBOX = "wallbox"
CONF_SETTINGS = "settings"
CONF_SWITCHES = "switches"
CONF_SENSORS = "sensors"
CONF_BINARY_SENSORS = "binary_sensors"
CONF_TEXT_SENSORS = "text_sensors"
CONF_DEFAULT_MQTT_PORT = "default_mqtt_port"

teslawbc_web_ns = cg.esphome_ns.namespace("teslawbc_web")
TeslaWbcWeb = teslawbc_web_ns.class_("TeslaWbcWeb", cg.Component)

# Browser and REST connections the page and Aperta keep open at once. Equal to
# ESP-IDF's httpd max_open_sockets (7): the server only closes the oldest
# connection for a new one once all 7 are in use, so the network stack must
# have a socket for each of them. With fewer, new connections are reset
# ("error in accept (23)") while idle keep-alive connections hold the rest.
HTTP_CLIENTS = 7
# Outgoing HTTP to the Wall Connector (vitals poll) and the web server's
# internal control socket, which ESPHome 2026.10 does not count.
EXTRA_SOCKETS = 2


def _consume_sockets(config):
    """Reserve network sockets for the web server's clients.

    ESPHome sizes CONFIG_LWIP_MAX_SOCKETS from what components register.
    web_server does this for its own clients; this component replaces it, so
    it has to register them itself.
    """
    add_httpd_clients = getattr(web_server_base, "add_httpd_clients", None)
    if add_httpd_clients is not None:  # ESPHome 2026.11+
        add_httpd_clients(HTTP_CLIENTS, "teslawbc_web")
    else:
        socket.consume_sockets(HTTP_CLIENTS, "teslawbc_web")(config)
    socket.consume_sockets(EXTRA_SOCKETS, "teslawbc_web_extra")(config)
    return config


_SCHEMA = cv.Schema(
    {
        cv.GenerateID(): cv.declare_id(TeslaWbcWeb),
        cv.Required(CONF_MODE): cv.use_id(select.Select),
        cv.Required(CONF_TARGET): cv.use_id(number.Number),
        cv.Required(CONF_HEARTBEAT): cv.use_id(button.Button),
        cv.Optional(CONF_WALLBOX): cv.use_id(switch.Switch),
        cv.Optional(CONF_SETTINGS, default=[]): cv.ensure_list(cv.use_id(number.Number)),
        cv.Optional(CONF_SWITCHES, default=[]): cv.ensure_list(cv.use_id(switch.Switch)),
        cv.Optional(CONF_SENSORS, default=[]): cv.ensure_list(cv.use_id(sensor.Sensor)),
        cv.Optional(CONF_BINARY_SENSORS, default=[]): cv.ensure_list(
            cv.use_id(binary_sensor.BinarySensor)
        ),
        cv.Optional(CONF_TEXT_SENSORS, default=[]): cv.ensure_list(
            cv.use_id(text_sensor.TextSensor)
        ),
        cv.Optional(CONF_DEFAULT_MQTT_PORT, default=1883): cv.port,
    }
).extend(cv.COMPONENT_SCHEMA)

CONFIG_SCHEMA = cv.All(_SCHEMA, _consume_sockets)


def _page_array() -> str:
    """The web page, gzipped, as a C array."""
    html = (Path(__file__).parent / "index.html").read_bytes()
    data = gzip.compress(html, compresslevel=9, mtime=0)
    body = ",".join(str(b) for b in data)
    return (
        f"extern const uint8_t TESLAWBC_INDEX_HTML[] = {{{body}}};\n"
        f"extern const size_t TESLAWBC_INDEX_HTML_SIZE = {len(data)};"
    )


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)

    cg.add_global(cg.RawStatement(_page_array()))

    cg.add(var.set_mode(await cg.get_variable(config[CONF_MODE])))
    cg.add(var.set_target(await cg.get_variable(config[CONF_TARGET])))
    cg.add(var.set_heartbeat(await cg.get_variable(config[CONF_HEARTBEAT])))
    if CONF_WALLBOX in config:
        cg.add(var.set_wallbox(await cg.get_variable(config[CONF_WALLBOX])))
    for conf in config[CONF_SETTINGS]:
        cg.add(var.add_setting(await cg.get_variable(conf)))
    for conf in config[CONF_SWITCHES]:
        cg.add(var.add_switch(await cg.get_variable(conf)))
    for conf in config[CONF_SENSORS]:
        cg.add(var.add_sensor(await cg.get_variable(conf)))
    for conf in config[CONF_BINARY_SENSORS]:
        cg.add(var.add_binary_sensor(await cg.get_variable(conf)))
    for conf in config[CONF_TEXT_SENSORS]:
        cg.add(var.add_text_sensor(await cg.get_variable(conf)))
    cg.add(var.set_default_mqtt_port(config[CONF_DEFAULT_MQTT_PORT]))
    # Firmware upload from the page: enables multipart uploads in the web
    # server, with our own password-checked handler instead of /update.
    cg.add_define("USE_WEBSERVER_OTA")
    if CORE.is_esp32:
        add_idf_component(name="zorxx/multipart-parser", ref="1.0.1")
    if "mqtt" in CORE.config:
        cg.add_define("TESLAWBC_USE_MQTT")
