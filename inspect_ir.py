"""Interactive script to inspect Hunonic devices (including IR Smart Pro) and listen to MQTT payloads."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any

import aiohttp
import paho.mqtt.client as mqtt

from hunonic_client.api import (
    HunonicAPIClient,
    HunonicError,
    decrypt_bytes_payload,
    decrypt_bytes_with_keyiv,
)
from hunonic_client.const import (
    MQTT_BROKER,
    MQTT_PASSWORD,
    MQTT_USERNAME,
    MQTT_WS_PATH,
    MQTT_WS_PORT,
)


def _decrypt_message(raw: bytes, dev: dict[str, Any]) -> str:
    """Decrypt raw MQTT payload using device key/iv or root_id fallback."""
    key_b64 = dev.get("key") or dev.get("aesKey") or ""
    iv_b64 = dev.get("iv") or ""
    root_id = str(dev.get("root_id") or "")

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


async def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect Hunonic devices and MQTT payloads.")
    parser.add_argument("--listen", type=int, default=0, help="Seconds to listen on MQTT (0 = forever)")
    args = parser.parse_args()

    phone = os.environ.get("HUNONIC_PHONE") or input("So dien thoai Hunonic (vd 09xxxxxxxx): ").strip()
    password = os.environ.get("HUNONIC_PASSWORD") or getpass.getpass("Mat khau Hunonic: ")

    async with aiohttp.ClientSession() as session:
        client = HunonicAPIClient(session)
        print("\n[1/3] Dang dang nhap Mobile API...")
        try:
            profile = await client.login_mobile(phone, password)
        except HunonicError as exc:
            print(f"LOI DANG NHAP: {exc}")
            sys.exit(1)

        print(f"Dang nhap thanh cong! User: {profile.get('name')} (id={profile.get('id')})")

        print("\n[2/3] Dang lay danh sach nha va thiet bi...")
        homes = await client.get_homes_mobile()
        devices = await client.get_devices_mobile()

        print(f"Tim thay {len(homes)} nha, {len(devices)} thiet bi:\n")
        for idx, dev in enumerate(devices, 1):
            rt = dev.get("root_type")
            name = dev.get("name")
            state = dev.get("state")
            topicsub = dev.get("topicsub")
            topicpub = dev.get("topicpub")
            print(f"  {idx}. [{rt}] {name} | state={state}")
            print(f"     root_id={dev.get('root_id')}")
            print(f"     topicsub={topicsub}")
            print(f"     topicpub={topicpub}")

        dump_path = Path(__file__).parent / "devices_dump.json"
        dump_path.write_text(
            json.dumps({"homes": homes, "devices": devices}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nDa luu chi tiet thiet bi vao: {dump_path}")

        if not devices:
            print("Khong co thiet bi nao de lang nghe MQTT.")
            return

        # Pick broker from first device if available
        broker_host, broker_port, broker_user, broker_pass = (
            MQTT_BROKER,
            MQTT_WS_PORT,
            MQTT_USERNAME,
            MQTT_PASSWORD,
        )
        first_rt = str(devices[0].get("root_type") or "")
        first_rid = str(devices[0].get("root_id") or "")
        if first_rt and first_rid:
            try:
                brokers = await client.get_mqtt_info(first_rid, first_rt)
                if brokers:
                    b0 = brokers[0]
                    broker_host = str(b0.get("server") or broker_host)
                    broker_port = int(b0.get("port") or broker_port)
                    broker_user = str(b0.get("user") or broker_user)
                    broker_pass = str(b0.get("pass") or broker_pass)
            except Exception as exc:
                print(f"(Khong lay duoc broker dong, dung fallback: {exc})")

        topic_map: dict[str, dict[str, Any]] = {}
        for dev in devices:
            has_key = bool((dev.get("key") or dev.get("aesKey")) and dev.get("iv"))
            for key in ("topicpub", "topicsub"):
                t = dev.get(key)
                if isinstance(t, str) and t:
                    if t not in topic_map or has_key:
                        topic_map[t] = dev
                    if not t.endswith("/ok"):
                        ok_t = f"{t}/ok"
                        if ok_t not in topic_map or has_key:
                            topic_map[ok_t] = dev

        print(f"\n[3/3] Dang ket noi MQTT ws://{broker_host}:{broker_port}{MQTT_WS_PATH} ...")
        print(f"Dang subscribe {len(topic_map)} topic. Hay thu bam nut tren app/remote de xem goi tin!")
        print("Nhan Ctrl+C de dung.\n")

        mqtt_client = mqtt.Client(transport="websockets", protocol=mqtt.MQTTv311)
        mqtt_client.ws_set_options(path=MQTT_WS_PATH)
        mqtt_client.username_pw_set(broker_user, broker_pass)

        def on_connect(cl: mqtt.Client, _userdata: Any, _flags: Any, rc: int) -> None:
            print(f"MQTT connected (rc={rc})")
            for topic in topic_map:
                cl.subscribe(topic)

        def on_message(_cl: mqtt.Client, _userdata: Any, msg: mqtt.MQTTMessage) -> None:
            dev = topic_map.get(msg.topic, {})
            decoded = _decrypt_message(msg.payload, dev)
            print(f"[MQTT] topic={msg.topic}")
            print(f"       dev={dev.get('name')} ({dev.get('root_type')})")
            print(f"       payload={decoded}\n")

        mqtt_client.on_connect = on_connect
        mqtt_client.on_message = on_message
        mqtt_client.connect(broker_host, broker_port, keepalive=60)
        mqtt_client.loop_start()

        try:
            elapsed = 0
            while True:
                await asyncio.sleep(1)
                elapsed += 1
                if args.listen > 0 and elapsed >= args.listen:
                    break
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass
        finally:
            mqtt_client.loop_stop()
            mqtt_client.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nDa dung.")
