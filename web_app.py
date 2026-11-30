"""Standalone Web Control UI for Hunonic IR Smart Pro (irwifiv2 / irchildv2)."""

from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime
from typing import Any

import aiohttp
from aiohttp import web
import paho.mqtt.client as mqtt

from hunonic_client.api import (
    HunonicAPIClient,
    decrypt_bytes_payload,
    decrypt_bytes_with_keyiv,
    encrypt_bytes_payload,
    encrypt_bytes_with_keyiv,
)
from hunonic_client.const import (
    MQTT_BROKER,
    MQTT_PASSWORD,
    MQTT_USERNAME,
    MQTT_WS_PATH,
    MQTT_WS_PORT,
)

PHONE = os.environ.get("HUNONIC_PHONE", "")
PASSWORD = os.environ.get("HUNONIC_PASSWORD", "")
PORT = int(os.environ.get("PORT", "5679"))

STATE: dict[str, Any] = {
    "user_id": 0,
    "user_name": "",
    "mqtt_connected": False,
    "devices": [],
    "ac": {
        "name": "Điều hòa DAIKIN_152",
        "brand": 6,
        "power": 0,
        "temp": 25,
        "mode": 2,
        "fan": 1,
        "swingv": 15,
        "temp_min": 16,
        "temp_max": 30,
        "modes": [
            {"name": "cool", "code": 2},
            {"name": "dry", "code": 1},
            {"name": "fan", "code": 4},
            {"name": "auto", "code": 10},
            {"name": "heat", "code": 8},
        ],
        "fans": [
            {"name": "auto", "code": 1},
            {"name": "min", "code": 4},
            {"name": "med", "code": 3},
            {"name": "high", "code": 2},
        ],
        "swings": [
            {"name": "auto", "code": 15},
            {"name": "off", "code": 0},
        ],
        "topicsub": "",
        "topicpub": "",
        "key": "",
        "iv": "",
        "root_id": "",
        "index_in_root": 1,
    },
    "logs": [],
}

MQTT_CLIENT: mqtt.Client | None = None


def _add_log(msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    STATE["logs"].insert(0, f"[{ts}] {msg}")
    del STATE["logs"][30:]


def _decrypt(raw: bytes, key_b64: str, iv_b64: str, root_id: str) -> str:
    if key_b64 and iv_b64:
        try:
            return decrypt_bytes_with_keyiv(raw, key_b64, iv_b64)
        except Exception:
            pass
    if root_id:
        try:
            return decrypt_bytes_payload(raw, root_id)
        except Exception:
            pass
    return raw.decode("utf-8", errors="replace")


def _encrypt(payload_str: str, key_b64: str, iv_b64: str, root_id: str) -> bytes:
    if key_b64 and iv_b64:
        return encrypt_bytes_with_keyiv(payload_str, key_b64, iv_b64)
    return encrypt_bytes_payload(payload_str, root_id)


async def init_hunonic() -> None:
    global MQTT_CLIENT
    async with aiohttp.ClientSession() as session:
        client = HunonicAPIClient(session)
        profile = await client.login_mobile(PHONE, PASSWORD)
        STATE["user_id"] = int(profile.get("id", 0))
        STATE["user_name"] = str(profile.get("name", ""))
        devices = await client.get_devices_mobile()
        STATE["devices"] = devices

    parent_dev: dict[str, Any] = {}
    ac_dev: dict[str, Any] = {}
    for d in devices:
        if d.get("root_type") == "irwifiv2":
            parent_dev = d
        elif d.get("root_type") == "irchildv2":
            ac_dev = d

    ac = STATE["ac"]
    if parent_dev:
        ac["key"] = str(parent_dev.get("key") or parent_dev.get("aesKey") or "")
        ac["iv"] = str(parent_dev.get("iv") or "")
        ac["root_id"] = str(parent_dev.get("root_id") or "")
        ac["topicsub"] = str(parent_dev.get("topicsub") or "")
        ac["topicpub"] = str(parent_dev.get("topicpub") or "")
        try:
            ac["index_in_root"] = int(parent_dev.get("index_in_root") or 1)
        except ValueError:
            ac["index_in_root"] = 1

    if ac_dev:
        ac["name"] = str(ac_dev.get("name") or ac["name"])
        if not ac["topicsub"]:
            ac["topicsub"] = str(ac_dev.get("topicsub") or "")
        if not ac["topicpub"]:
            ac["topicpub"] = str(ac_dev.get("topicpub") or "")
        try:
            val = json.loads(ac_dev.get("value") or "{}")
            for k in ("power", "temp", "mode", "fan", "swingv", "brand"):
                if k in val:
                    ac[k] = int(val[k])
        except Exception:
            pass
        for r in ac_dev.get("remote", []):
            kn = r.get("key_name")
            kv = r.get("key_value")
            try:
                if kn == "temp_min":
                    ac["temp_min"] = int(kv)
                elif kn == "temp_max":
                    ac["temp_max"] = int(kv)
                elif kn == "mode":
                    ac["modes"] = json.loads(kv)
                elif kn == "fan":
                    ac["fans"] = json.loads(kv)
                elif kn == "swingv":
                    ac["swings"] = json.loads(kv)
            except Exception:
                pass

    _add_log(f"Logged in as {STATE['user_name']} (id={STATE['user_id']})")

    mqtt_cl = mqtt.Client(transport="websockets", protocol=mqtt.MQTTv311)
    mqtt_cl.ws_set_options(path=MQTT_WS_PATH)
    mqtt_cl.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)

    def on_connect(cl: mqtt.Client, _ud: Any, _fl: Any, rc: int) -> None:
        STATE["mqtt_connected"] = rc == 0
        _add_log(f"MQTT connected (rc={rc})")
        if ac["topicpub"]:
            cl.subscribe(ac["topicpub"])
        if ac["topicsub"]:
            cl.subscribe(ac["topicsub"])

    def on_disconnect(_cl: mqtt.Client, _ud: Any, rc: int) -> None:
        STATE["mqtt_connected"] = False
        _add_log(f"MQTT disconnected (rc={rc})")

    def on_message(_cl: mqtt.Client, _ud: Any, msg: mqtt.MQTTMessage) -> None:
        text = _decrypt(msg.payload, ac["key"], ac["iv"], ac["root_id"])
        _add_log(f"RX {msg.topic.split('/')[-1]}: {text}")
        try:
            data = json.loads(text)
            if "power" in data and "temp" in data:
                for k in ("power", "temp", "mode", "fan", "swingv", "brand"):
                    if k in data:
                        ac[k] = int(data[k])
        except Exception:
            pass

    mqtt_cl.on_connect = on_connect
    mqtt_cl.on_disconnect = on_disconnect
    mqtt_cl.on_message = on_message
    mqtt_cl.connect(MQTT_BROKER, MQTT_WS_PORT, keepalive=60)
    mqtt_cl.loop_start()
    MQTT_CLIENT = mqtt_cl


async def handle_state(_req: web.Request) -> web.Response:
    ac = STATE["ac"]
    devices_summary = [
        {
            "name": d.get("name", ""),
            "root_type": d.get("root_type", ""),
            "root_id": d.get("root_id", ""),
            "state": str(d.get("state", "")),
            "room_name": d.get("room_name", ""),
            "version": str(d.get("version", "")),
        }
        for d in STATE["devices"]
    ]
    return web.json_response(
        {
            "user_name": STATE["user_name"],
            "mqtt_connected": STATE["mqtt_connected"],
            "devices": devices_summary,
            "ac": {
                "name": ac["name"],
                "power": ac["power"],
                "temp": ac["temp"],
                "mode": ac["mode"],
                "fan": ac["fan"],
                "swingv": ac["swingv"],
                "temp_min": ac["temp_min"],
                "temp_max": ac["temp_max"],
                "modes": ac["modes"],
                "fans": ac["fans"],
                "swings": ac["swings"],
            },
            "logs": STATE["logs"],
        }
    )


def _publish_ac_patch(patch: dict[str, int]) -> dict[str, Any]:
    """Update AC state from *patch*, encrypt, and publish to MQTT."""
    ac = STATE["ac"]
    for k in ("power", "temp", "mode", "fan", "swingv"):
        if k in patch:
            ac[k] = int(patch[k])
    ac["temp"] = max(ac["temp_min"], min(ac["temp_max"], ac["temp"]))

    cmd = {
        "irwifiv2": ac["index_in_root"],
        "type": 1,
        "brand": ac["brand"],
        "power": ac["power"],
        "temp": ac["temp"],
        "mode": ac["mode"],
        "fan": ac["fan"],
        "act": 0,
        "u": STATE["user_id"],
        "swingv": ac["swingv"],
    }
    payload_str = json.dumps(cmd, separators=(",", ":"))
    raw_bytes = _encrypt(payload_str, ac["key"], ac["iv"], ac["root_id"])
    res = MQTT_CLIENT.publish(ac["topicsub"], raw_bytes, qos=0)
    _add_log(f"TX: {payload_str} (rc={res.rc})")
    return {"ok": res.rc == 0, "cmd": cmd}


def parse_vietnamese_voice(text: str, ac: dict[str, Any]) -> dict[str, int]:
    """Parse natural Vietnamese voice command into an AC control patch."""
    s = " ".join(text.lower().strip().split())
    patch: dict[str, int] = {}

    if any(w in s for w in ("tắt đảo gió", "dừng đảo gió", "ngừng đảo gió", "tắt vẫy")):
        patch["swingv"] = 0
    elif any(w in s for w in ("đảo gió", "vẫy gió", "bật vẫy")):
        patch["swingv"] = 15

    if "tắt" in s and "đảo gió" not in s and "vẫy" not in s:
        patch["power"] = 0
    elif any(w in s for w in ("bật", "mở")):
        patch["power"] = 1

    # Mode detection
    if any(w in s for w in ("làm lạnh", "làm mát", "cool")):
        patch["mode"] = 2
    elif any(w in s for w in ("hút ẩm", "khô", "dry")):
        patch["mode"] = 1
    elif any(w in s for w in ("chỉ quạt", "quạt gió")):
        patch["mode"] = 4
    elif any(w in s for w in ("sưởi", "làm ấm", "heat")):
        patch["mode"] = 8
    elif "tự động" in s and "quạt" not in s:
        patch["mode"] = 10

    # Fan speed detection
    if any(w in s for w in ("quạt mạnh", "gió mạnh", "quạt cao", "gió to", "high")):
        patch["fan"] = 2
    elif any(w in s for w in ("quạt vừa", "gió vừa", "trung bình", "med")):
        patch["fan"] = 3
    elif any(w in s for w in ("quạt nhỏ", "quạt nhẹ", "gió nhẹ", "quạt thấp", "min")):
        patch["fan"] = 4
    elif "quạt tự động" in s or "gió tự động" in s:
        patch["fan"] = 1

    # Explicit temperature (e.g., "24 độ", "nhiệt độ 25", "đặt 22")
    m = re.search(r"(\d{2})\s*(?:độ|do|c)?", s)
    if m:
        val = int(m.group(1))
        if ac["temp_min"] <= val <= ac["temp_max"]:
            patch["temp"] = val
            patch.setdefault("power", 1)
    elif any(w in s for w in ("tăng", "nóng quá", "lên")):
        patch["temp"] = min(ac["temp_max"], ac["temp"] + 1)
        patch.setdefault("power", 1)
    elif any(w in s for w in ("giảm", "lạnh quá", "mát hơn", "xuống")):
        patch["temp"] = max(ac["temp_min"], ac["temp"] - 1)
        patch.setdefault("power", 1)

    if patch and "power" not in patch:
        patch["power"] = 1
    return patch


async def handle_control(req: web.Request) -> web.Response:
    if not MQTT_CLIENT or not STATE["mqtt_connected"]:
        return web.json_response({"ok": False, "error": "MQTT chưa kết nối"}, status=503)
    body = await req.json()
    patch = {k: int(body[k]) for k in ("power", "temp", "mode", "fan", "swingv") if k in body}
    return web.json_response(_publish_ac_patch(patch))


async def handle_voice_text(req: web.Request) -> web.Response:
    if not MQTT_CLIENT or not STATE["mqtt_connected"]:
        return web.json_response({"ok": False, "error": "MQTT chưa kết nối"}, status=503)
    body = await req.json()
    text = str(body.get("text", "")).strip()
    if not text:
        return web.json_response({"ok": False, "error": "Chưa có nội dung giọng nói"}, status=400)
    patch = parse_vietnamese_voice(text, STATE["ac"])
    if not patch:
        _add_log(f"VOICE (ignored): {text}")
        return web.json_response({"ok": False, "text": text, "error": "Không nhận diện được lệnh điều hòa"})
    _add_log(f"VOICE: \"{text}\" -> {patch}")
    result = _publish_ac_patch(patch)
    result["text"] = text
    result["patch"] = patch
    return web.json_response(result)


HTML_PAGE = """<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Home Assistant — Hunonic</title>
  <style>
    :root {
      color-scheme: light;
      --ha-blue: #03a9f4;
      --ha-blue-dark: #0288d1;
      --bg: #f5f5f5;
      --card: #ffffff;
      --text: #212121;
      --text-sec: #727272;
      --divider: #e0e0e0;
      --chip-bg: #eef2f6;
      --shadow: 0 2px 6px rgba(0, 0, 0, 0.06);
      --green: #2e7d32;
      --green-bg: #e8f5e9;
      --red: #c62828;
      --red-bg: #ffebee;
    }
    * { box-sizing: border-box; font-family: Roboto, "Segoe UI", system-ui, -apple-system, sans-serif; }
    html, body { margin: 0; padding: 0; height: 100%; background: var(--bg); color: var(--text); }
    .app { display: flex; flex-direction: column; min-height: 100vh; width: 100%; }

    /* Top App Bar */
    .topbar {
      height: 56px;
      background: var(--ha-blue);
      color: #fff;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 20px;
      box-shadow: 0 2px 4px rgba(0,0,0,0.12);
      position: sticky;
      top: 0;
      z-index: 20;
    }
    .topbar-left { display: flex; align-items: center; gap: 14px; font-size: 19px; font-weight: 500; }
    .topbar-right { display: flex; align-items: center; gap: 10px; font-size: 13px; }
    .pill {
      padding: 5px 12px;
      border-radius: 999px;
      background: rgba(255,255,255,0.18);
      color: #fff;
      font-weight: 500;
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    .dot { width: 8px; height: 8px; border-radius: 50%; background: #ffcdd2; }
    .dot.ok { background: #69f0ae; }

    /* Shell Body */
    .shell { display: flex; flex: 1; width: 100%; }
    .sidebar {
      width: 230px;
      background: var(--card);
      border-right: 1px solid var(--divider);
      padding: 12px 8px;
      display: flex;
      flex-direction: column;
      gap: 4px;
      flex-shrink: 0;
    }
    .nav-item {
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 10px 14px;
      border-radius: 8px;
      color: var(--text);
      font-size: 14px;
      font-weight: 500;
      cursor: pointer;
      border: 0;
      background: transparent;
      text-align: left;
    }
    .nav-item:hover { background: #f1f5f9; }
    .nav-item.active { background: #e1f5fe; color: var(--ha-blue-dark); }
    .nav-footer { margin-top: auto; padding: 12px 14px; font-size: 12px; color: var(--text-sec); border-top: 1px solid var(--divider); }

    /* Main Content Full Screen */
    .main {
      flex: 1;
      padding: 20px;
      width: 100%;
    }
    .page { display: none; width: 100%; }
    .page.active { display: block; }
    .dashboard-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
      gap: 16px;
      align-items: start;
      width: 100%;
    }
    .mobile-nav {
      display: none;
      background: var(--card);
      border-bottom: 1px solid var(--divider);
      padding: 6px 10px;
      gap: 6px;
    }
    .mobile-nav .nav-item { flex: 1; justify-content: center; padding: 8px; font-size: 13px; }
    .device-table { width: 100%; border-collapse: collapse; font-size: 14px; }
    .device-table th, .device-table td { text-align: left; padding: 12px 10px; border-bottom: 1px solid #f0f0f0; }
    .device-table th { font-size: 12px; text-transform: uppercase; color: var(--text-sec); font-weight: 600; }
    .card {
      background: var(--card);
      border: 1px solid var(--divider);
      border-radius: 12px;
      padding: 18px 20px;
      box-shadow: var(--shadow);
    }
    .card-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      margin-bottom: 16px;
    }
    .card-title { font-size: 17px; font-weight: 500; color: var(--text); }
    .card-sub { font-size: 12px; color: var(--text-sec); margin-top: 2px; }

    /* Thermostat Dial */
    .thermostat-wrap { display: flex; flex-direction: column; align-items: center; padding: 8px 0 16px; }
    .dial {
      width: 210px;
      height: 210px;
      border-radius: 50%;
      border: 12px solid #e0e0e0;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      transition: border-color .2s;
      background: #fafafa;
    }
    .dial.on { border-color: var(--ha-blue); background: #f0f9ff; }
    .dial-state { font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: .5px; color: var(--text-sec); }
    .dial.on .dial-state { color: var(--ha-blue-dark); }
    .dial-temp { font-size: 52px; font-weight: 400; line-height: 1.1; margin: 4px 0; }
    .dial-controls { display: flex; align-items: center; gap: 16px; margin-top: 14px; }
    .icon-btn {
      width: 44px;
      height: 44px;
      border-radius: 50%;
      border: 1px solid var(--divider);
      background: #fff;
      color: var(--text);
      font-size: 22px;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      box-shadow: 0 1px 3px rgba(0,0,0,0.08);
    }
    .icon-btn:hover { background: #f5f5f5; }
    .power-btn {
      height: 44px;
      padding: 0 22px;
      border-radius: 999px;
      border: 0;
      font-size: 14px;
      font-weight: 600;
      cursor: pointer;
      transition: .15s;
    }
    .power-btn.is-off { background: var(--green-bg); color: var(--green); }
    .power-btn.is-on { background: var(--red-bg); color: var(--red); }

    /* HA Controls & Chips */
    .section-label { font-size: 12px; font-weight: 600; text-transform: uppercase; color: var(--text-sec); margin: 16px 0 8px; letter-spacing: .4px; }
    .chip-grid { display: flex; flex-wrap: wrap; gap: 8px; }
    .chip {
      flex: 1 1 78px;
      padding: 10px 12px;
      border-radius: 10px;
      border: 1px solid var(--divider);
      background: #fff;
      color: var(--text);
      font-size: 13px;
      font-weight: 500;
      cursor: pointer;
      text-align: center;
      transition: .15s;
    }
    .chip:hover { background: #f8fafc; }
    .chip.active { background: #e1f5fe; border-color: var(--ha-blue); color: var(--ha-blue-dark); font-weight: 600; }

    /* Entities List */
    .entity-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 12px 0;
      border-bottom: 1px solid #f0f0f0;
      font-size: 14px;
    }
    .entity-row:last-child { border-bottom: 0; }
    .entity-name { font-weight: 500; }
    .entity-val { color: var(--text-sec); font-weight: 500; }
    .state-badge { padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; }
    .state-badge.on { background: var(--green-bg); color: var(--green); }
    .state-badge.off { background: #eeeeee; color: var(--text-sec); }

    /* Logbook */
    .logs {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 12.5px;
      color: #334155;
      background: #f8fafc;
      border: 1px solid var(--divider);
      border-radius: 8px;
      padding: 14px;
      height: calc(100vh - 210px);
      min-height: 320px;
      overflow-y: auto;
      white-space: pre-wrap;
      line-height: 1.6;
    }

    @media (max-width: 768px) {
      .sidebar { display: none; }
      .mobile-nav { display: flex; }
      .main { padding: 12px; }
      .dashboard-grid { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <div class="app">
    <header class="topbar">
      <div class="topbar-left">
        <svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor"><path d="M10 20v-6h4v6h5v-8h3L12 3 2 12h3v8z"/></svg>
        <span>Home Assistant — Hunonic IR</span>
      </div>
      <div class="topbar-right">
        <span class="pill"><span class="dot" id="mqttDot"></span><span id="mqttText">Đang kết nối...</span></span>
        <span class="pill" id="userBadge">User</span>
      </div>
    </header>

    <div class="mobile-nav">
      <button class="nav-item active" data-page="overview" onclick="showPage('overview')">❄️ Tổng quan</button>
      <button class="nav-item" data-page="devices" onclick="showPage('devices')">🔌 Thiết bị</button>
      <button class="nav-item" data-page="logs" onclick="showPage('logs')">📜 Nhật ký</button>
    </div>

    <div class="shell">
      <aside class="sidebar">
        <button class="nav-item active" data-page="overview" onclick="showPage('overview')">
          <span>❄️</span><span>Tổng quan</span>
        </button>
        <button class="nav-item" data-page="devices" onclick="showPage('devices')">
          <span>🔌</span><span>Thiết bị</span>
        </button>
        <button class="nav-item" data-page="logs" onclick="showPage('logs')">
          <span>📜</span><span>Nhật ký MQTT</span>
        </button>
        <div class="nav-footer">
          Hunonic Cloud Bridge<br/>Port 5679 · Light UI
        </div>
      </aside>

      <main class="main">
        <!-- PAGE 1: TỔNG QUAN -->
        <div class="page active" id="page-overview">
          <div class="dashboard-grid">
            <section class="card" id="cardClimate">
              <div class="card-header">
                <div>
                  <div class="card-title" id="acName">Điều hòa DAIKIN_152</div>
                  <div class="card-sub">climate.dieu_hoa_daikin_152 · IR Smart Pro</div>
                </div>
                <span class="state-badge off" id="powerBadge">Tắt</span>
              </div>

              <div class="thermostat-wrap">
                <div class="dial" id="dialRing">
                  <div class="dial-state" id="dialState">ĐÃ TẮT</div>
                  <div class="dial-temp"><span id="tempVal">--</span>°C</div>
                  <div style="font-size:12px;color:var(--text-sec)" id="dialMeta">Mục tiêu</div>
                </div>
                <div class="dial-controls">
                  <button class="icon-btn" onclick="changeTemp(-1)" title="Giảm nhiệt độ">−</button>
                  <button class="power-btn is-off" id="btnPower" onclick="togglePower()">BẬT ĐIỀU HÒA</button>
                  <button class="icon-btn" onclick="changeTemp(1)" title="Tăng nhiệt độ">+</button>
                </div>
              </div>

              <div class="section-label">Chế độ hoạt động (Mode)</div>
              <div class="chip-grid" id="modesGrid"></div>

              <div class="section-label">Tốc độ quạt (Fan)</div>
              <div class="chip-grid" id="fansGrid"></div>

              <div class="section-label">Đảo gió (Swing)</div>
              <div class="chip-grid" id="swingsGrid"></div>
            </section>

            <section class="card">
              <div class="card-header">
                <div>
                  <div class="card-title">Trạng thái đồng bộ</div>
                  <div class="card-sub">Thông số hiện tại của điều hòa</div>
                </div>
              </div>
              <div class="entity-row">
                <span class="entity-name">IR trung tâm (irwifiv2)</span>
                <span class="state-badge on" id="hubBadge">Online</span>
              </div>
              <div class="entity-row">
                <span class="entity-name">Trạng thái điều hòa</span>
                <span class="entity-val" id="entPower">--</span>
              </div>
              <div class="entity-row">
                <span class="entity-name">Nhiệt độ cài đặt</span>
                <span class="entity-val" id="entTemp">--</span>
              </div>
              <div class="entity-row">
                <span class="entity-name">Chế độ hiện tại</span>
                <span class="entity-val" id="entMode">--</span>
              </div>
              <div class="entity-row">
                <span class="entity-name">Tốc độ quạt</span>
                <span class="entity-val" id="entFan">--</span>
              </div>
              <div class="entity-row">
                <span class="entity-name">Đảo gió</span>
                <span class="entity-val" id="entSwing">--</span>
              </div>
            </section>
          </div>
        </div>

        <!-- PAGE 2: THIẾT BỊ -->
        <div class="page" id="page-devices">
          <section class="card">
            <div class="card-header">
              <div>
                <div class="card-title">Danh sách thiết bị Hunonic</div>
                <div class="card-sub">Tất cả thiết bị đồng bộ từ tài khoản</div>
              </div>
            </div>
            <div style="overflow-x:auto;">
              <table class="device-table">
                <thead>
                  <tr>
                    <th>Tên thiết bị</th>
                    <th>Loại (root_type)</th>
                    <th>Phòng</th>
                    <th>Root ID</th>
                    <th>Phiên bản</th>
                    <th>Trạng thái</th>
                  </tr>
                </thead>
                <tbody id="devicesTableBody"></tbody>
              </table>
            </div>
          </section>
        </div>

        <!-- PAGE 3: NHẬT KÝ MQTT -->
        <div class="page" id="page-logs">
          <section class="card">
            <div class="card-header">
              <div>
                <div class="card-title">Nhật ký MQTT (Logbook)</div>
                <div class="card-sub">Lệnh gửi đi (TX) &amp; phản hồi thiết bị (RX) theo thời gian thực</div>
              </div>
            </div>
            <div class="logs" id="logsBox"></div>
          </section>
        </div>
      </main>
    </div>
  </div>

  <script>
    let cur = null;

    function findName(items, code) {
      const found = (items || []).find(i => i.code === code);
      return found ? found.name.toUpperCase() : String(code);
    }

    function showPage(pageName) {
      document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
      const target = document.getElementById('page-' + pageName);
      if (target) target.classList.add('active');
      document.querySelectorAll('.nav-item').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.page === pageName);
      });
      if (location.hash !== '#' + pageName) {
        history.replaceState(null, '', '#' + pageName);
      }
    }

    const initialHash = (location.hash || '#overview').replace('#', '');
    if (['overview', 'devices', 'logs'].includes(initialHash)) {
      showPage(initialHash);
    }

    async function fetchState() {
      const r = await fetch('/api/state');
      const d = await r.json();
      cur = d.ac;

      document.getElementById('acName').textContent = cur.name;
      document.getElementById('userBadge').textContent = d.user_name || 'User';

      const dot = document.getElementById('mqttDot');
      const mqttText = document.getElementById('mqttText');
      dot.className = 'dot ' + (d.mqtt_connected ? 'ok' : '');
      mqttText.textContent = d.mqtt_connected ? 'MQTT Online' : 'Offline';

      const isOn = !!cur.power;
      document.getElementById('tempVal').textContent = cur.temp;
      document.getElementById('dialRing').className = 'dial ' + (isOn ? 'on' : '');
      document.getElementById('dialState').textContent = isOn ? findName(cur.modes, cur.mode) : 'ĐÃ TẮT';
      document.getElementById('dialMeta').textContent = isOn ? ('Quạt: ' + findName(cur.fans, cur.fan)) : 'Nhấn Bật để chạy';

      const pBadge = document.getElementById('powerBadge');
      pBadge.textContent = isOn ? 'Đang bật' : 'Đã tắt';
      pBadge.className = 'state-badge ' + (isOn ? 'on' : 'off');

      const bp = document.getElementById('btnPower');
      bp.textContent = isOn ? 'TẮT ĐIỀU HÒA' : 'BẬT ĐIỀU HÒA';
      bp.className = 'power-btn ' + (isOn ? 'is-on' : 'is-off');

      renderButtons('modesGrid', cur.modes, cur.mode, 'mode');
      renderButtons('fansGrid', cur.fans, cur.fan, 'fan');
      renderButtons('swingsGrid', cur.swings, cur.swingv, 'swingv');

      document.getElementById('entPower').textContent = isOn ? 'Bật (ON)' : 'Tắt (OFF)';
      document.getElementById('entTemp').textContent = cur.temp + ' °C';
      document.getElementById('entMode').textContent = findName(cur.modes, cur.mode);
      document.getElementById('entFan').textContent = findName(cur.fans, cur.fan);
      document.getElementById('entSwing').textContent = findName(cur.swings, cur.swingv);

      const tbody = document.getElementById('devicesTableBody');
      if (tbody) {
        tbody.innerHTML = (d.devices || []).map(dev => {
          const online = dev.state === '1';
          return `<tr>
            <td style="font-weight:500">${dev.name}</td>
            <td><code>${dev.root_type}</code></td>
            <td>${dev.room_name || '-'}</td>
            <td style="font-family:monospace;font-size:12px">${dev.root_id}</td>
            <td>${dev.version || '-'}</td>
            <td><span class="state-badge ${online ? 'on' : 'off'}">${online ? 'Online' : 'Offline'}</span></td>
          </tr>`;
        }).join('');
      }

      document.getElementById('logsBox').textContent = d.logs.join('\\n');
    }

    function renderButtons(elId, items, activeCode, field) {
      const el = document.getElementById(elId);
      el.innerHTML = items.map(it =>
        `<button class="chip ${it.code === activeCode ? 'active' : ''}" onclick="send({${field}:${it.code}})">${it.name.toUpperCase()}</button>`
      ).join('');
    }

    async function send(patch) {
      await fetch('/api/control', {
        method: 'POST',
        headers: {'Content-Type':'application/json'},
        body: JSON.stringify(patch)
      });
      await fetchState();
    }

    function togglePower() {
      if (!cur) return;
      send({ power: cur.power ? 0 : 1 });
    }

    function changeTemp(delta) {
      if (!cur) return;
      const next = Math.max(cur.temp_min, Math.min(cur.temp_max, cur.temp + delta));
      send({ temp: next, power: 1 });
    }

    fetchState();
    setInterval(fetchState, 2000);
  </script>
</body>
</html>
"""


async def handle_index(_req: web.Request) -> web.Response:
    return web.Response(text=HTML_PAGE, content_type="text/html")


async def on_startup(_app: web.Application) -> None:
    await init_hunonic()


async def on_cleanup(_app: web.Application) -> None:
    if MQTT_CLIENT:
        MQTT_CLIENT.loop_stop()
        MQTT_CLIENT.disconnect()


def main() -> None:
    app = web.Application()
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    app.router.add_get("/", handle_index)
    app.router.add_get("/api/state", handle_state)
    app.router.add_post("/api/control", handle_control)
    app.router.add_post("/api/voice-text", handle_voice_text)
    web.run_app(app, host="0.0.0.0", port=PORT)


if __name__ == "__main__":
    main()
