"""Opt-in Zigbee2MQTT bridge with an explicit per-device allowlist."""

import copy
import ipaddress
import json
import re
import threading
from pathlib import Path

from atomic_state import atomic_text, state_lock

DEFAULT = {
    "enabled": False,
    "host": "127.0.0.1",
    "port": 1883,
    "tls": False,
    "username": "",
    "base_topic": "zigbee2mqtt",
    "allowed": [],
}


def validate(value):
    if not isinstance(value, dict) or set(value) - set(DEFAULT):
        raise ValueError("Unknown smart-home setting.")
    result = {**DEFAULT, **value}
    for field in ("enabled", "tls"):
        if type(result[field]) is not bool:
            raise ValueError("Choose whether smart-home access and TLS are enabled.")
    host = result["host"]
    if host == "localhost":
        host = "127.0.0.1"
    try:
        address = ipaddress.ip_address(host)
    except (ValueError, TypeError):
        raise ValueError(
            "Use the local MQTT broker IP address, not a website URL."
        ) from None
    if (
        not (address.is_private or address.is_loopback)
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address.is_reserved
    ):
        raise ValueError("Only a home-network or loopback MQTT broker is allowed.")
    result["host"] = str(address)
    if type(result["port"]) is not int or result["port"] not in (1883, 8883):
        raise ValueError("Use MQTT port 1883 or TLS port 8883.")
    if not isinstance(result["username"], str) or len(result["username"]) > 128:
        raise ValueError("Invalid MQTT username.")
    if not isinstance(result["base_topic"], str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,64}", result["base_topic"]
    ):
        raise ValueError("Use a simple Zigbee2MQTT base topic.")
    allowed = result["allowed"]
    if (
        not isinstance(allowed, list)
        or len(allowed) > 50
        or any(
            not isinstance(item, str) or not re.fullmatch(r"0x[0-9a-fA-F]{16}", item)
            for item in allowed
        )
    ):
        raise ValueError("Allow up to 50 discovered device IDs.")
    result["allowed"] = sorted(set(allowed))
    return result


class SmartHome:
    def __init__(self, root):
        self.path = Path(root) / "companion-smart-home.json"
        self.lock = threading.RLock()
        self.lifecycle = threading.RLock()
        self.client = None
        self.devices = {}
        self.connected = False
        self.connection_config = None
        self.error = ""
        self.generation = 0

    def config(self):
        try:
            return validate(json.loads(self.path.read_text(encoding="utf8")))
        except (OSError, ValueError, TypeError):
            return copy.deepcopy(DEFAULT)

    def configure(self, value, password=None):
        if not isinstance(value, dict):
            raise ValueError("Smart-home settings must be an object.")
        with self.lifecycle:
            with self.lock, state_lock(self.path):
                config = validate({**self.config(), **value})
                if password is not None:
                    if not isinstance(password, str) or len(password) > 500:
                        raise ValueError("Invalid broker password.")
                    from credentials import get_cloud_key, set_cloud_key

                    previous_password = get_cloud_key("companion_mqtt")
                    set_cloud_key("companion_mqtt", password)
                try:
                    atomic_text(self.path, json.dumps(config))
                except OSError:
                    if password is not None:
                        set_cloud_key("companion_mqtt", previous_password)
                    raise
                self.connected = False
                self.generation += 1
            # Joining the MQTT thread while holding its callback lock would deadlock.
            self.stop()
            if config["enabled"]:
                self.start()
            return self.status()

    def _message(self, client, userdata, message):
        if client is not self.client or len(message.payload) > 65536:
            return
        config = self.config()
        if not config["enabled"]:
            return
        try:
            value = json.loads(message.payload)
        except (ValueError, UnicodeError):
            return
        with self.lock:
            if (
                client is not self.client
                or config != self.config()
                or config != self.connection_config
            ):
                return
            if message.topic == config["base_topic"] + "/bridge/devices" and isinstance(
                value, list
            ):
                discovered = {}
                for row in value[:200]:
                    if not isinstance(row, dict) or row.get("type") == "Coordinator":
                        continue
                    ident, name = row.get("ieee_address", ""), row.get(
                        "friendly_name", ""
                    )
                    if not isinstance(ident, str) or not re.fullmatch(
                        r"0x[0-9a-fA-F]{16}", ident
                    ):
                        continue
                    if not isinstance(name, str) or not re.fullmatch(
                        r"[A-Za-z0-9 ._-]{1,100}", name
                    ):
                        continue
                    definition = row.get("definition") or {}
                    exposes = (
                        definition.get("exposes", [])
                        if isinstance(definition, dict)
                        else []
                    )
                    exposes = exposes if isinstance(exposes, list) else []
                    # Only a switch/light state endpoint. Locks, covers, heating and pairing are not exposed.
                    supported = any(
                        isinstance(expose, dict)
                        and expose.get("type") in ("switch", "light")
                        for expose in exposes
                    )
                    if supported:
                        discovered[ident] = {
                            "id": ident,
                            "name": name,
                            "state": self.devices.get(ident, {}).get(
                                "state", "unknown"
                            ),
                        }
                self.devices = discovered
            elif isinstance(value, dict) and value.get("state") in ("ON", "OFF"):
                for row in self.devices.values():
                    unique_name = sum(device['name'] == row['name'] for device in self.devices.values()) == 1
                    if (message.topic == config["base_topic"] + "/" + row["id"]
                            or (unique_name and message.topic == config["base_topic"] + "/" + row["name"])):
                        row["state"] = value["state"]

    def start(self):
        with self.lock:
            config = self.config()
            if not config["enabled"] or self.client is not None:
                return
            try:
                import paho.mqtt.client as mqtt
                from credentials import get_cloud_key

                client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
                if config["username"]:
                    client.username_pw_set(
                        config["username"], get_cloud_key("companion_mqtt")
                    )
                if config["tls"]:
                    client.tls_set()
                self.client = client
                self.connection_config = copy.deepcopy(config)

                def connected(connection, userdata, flags, reason, properties):
                    with self.lock:
                        if connection is not self.client:
                            return
                        self.connected = reason == 0
                        self.error = (
                            ""
                            if self.connected
                            else "The broker rejected the connection."
                        )
                        if self.connected:
                            connection.subscribe(
                                [
                                    (config["base_topic"] + "/bridge/devices", 0),
                                    (config["base_topic"] + "/+", 0),
                                ]
                            )

                def disconnected(connection, userdata, flags, reason, properties):
                    with self.lock:
                        if connection is self.client:
                            self.connected = False

                def connect_failed(connection, userdata):
                    with self.lock:
                        if connection is self.client:
                            self.connected = False
                            self.error = "The home MQTT broker is unreachable. Check its IP, port and TLS settings."

                client.on_connect = connected
                client.on_disconnect = disconnected
                client.on_connect_fail = connect_failed
                client.on_message = self._message
                client.connect_async(config["host"], config["port"], keepalive=30)
                client.loop_start()
            except ImportError:
                self.client = None
                self.error = "Install the optional paho-mqtt runtime before connecting."
            except Exception:
                self.client = None
                self.error = "Could not connect to the configured home MQTT broker."

    def stop(self):
        with self.lock:
            client, self.client = self.client, None
            self.connected = False
            self.connection_config = None
            self.devices = {}
            self.generation += 1
        if client is not None:
            try:
                client.disconnect()
            finally:
                client.loop_stop()

    def status(self):
        with self.lock:
            config = self.config()
            from credentials import get_cloud_key

            return {
                "config": config,
                "connected": self.connected and config == self.connection_config,
                "error": (
                    "Home settings changed in another session. Save and reconnect."
                    if self.connected and config != self.connection_config
                    else self.error
                ),
                "password_set": bool(get_cloud_key("companion_mqtt")),
                "devices": [
                    {**row, "allowed": ident in config["allowed"]}
                    for ident, row in self.devices.items()
                ],
            }

    def prepare(self, ident, state):
        with self.lock:
            config = self.config()
            if not config["enabled"] or not self.connected:
                raise ValueError("Connect the home MQTT broker first.")
            if config != self.connection_config:
                raise ValueError(
                    "Home settings changed. Save and reconnect before reviewing this device."
                )
            if (
                state not in ("ON", "OFF")
                or ident not in config["allowed"]
                or ident not in self.devices
            ):
                raise ValueError(
                    "Choose an explicitly allowed plug or light and ON/OFF."
                )
            return {
                "id": ident,
                "state": state,
                "name": self.devices[ident]["name"],
                "generation": self.generation,
                "broker": config["host"],
                "port": config["port"],
                "base_topic": config["base_topic"],
            }

    def execute(self, prepared):
        with self.lock:
            current = self.prepare(prepared["id"], prepared["state"])
            if current != prepared:
                raise ValueError(
                    "The connection or device changed. Review the action again."
                )
            result = self.client.publish(
                current["base_topic"] + "/" + current["id"] + "/set",
                json.dumps({"state": current["state"]}),
                qos=1,
                retain=False,
            )
            if result.rc != 0:
                raise ValueError("The MQTT command was not accepted by the broker.")
            return {
                "ok": True,
                "command_sent": True,
                "confirmed_state": self.devices[prepared["id"]]["state"],
                "message": "Command sent; device-state confirmation comes from the broker.",
            }


_home = None


def home():
    global _home
    if _home is None:
        from config import BASE_DIR

        _home = SmartHome(BASE_DIR / "desktop-profile")
    return _home


TOOLS = [
    {
        "name": "home.devices",
        "description": "Read configured Zigbee2MQTT lights and switches and their actual reported state.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "home.set_state",
        "description": "Send ON or OFF to one owner-allowed Zigbee2MQTT light or switch. The broker must already be connected. A sent command is not proof the device changed state.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "pattern": "^0x[0-9a-fA-F]{16}$"},
                "state": {"type": "string", "enum": ["ON", "OFF"]},
            },
            "required": ["id", "state"],
            "additionalProperties": False,
        },
    },
]
