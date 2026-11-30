# Homesmart — Hunonic IR Smart Pro Web Control

Web điều khiển thiết bị **Hunonic IR Smart Pro** (`irwifiv2` / `irchildv2`) theo giao diện Home Assistant (Light Theme), giao tiếp trực tiếp qua Hunonic Mobile API & MQTT-over-WebSocket.

## Cài đặt & Chạy

```bash
pip install -r requirements.txt
export HUNONIC_PHONE="03xxxxxxxx"
export HUNONIC_PASSWORD="your_password"
export PORT="5679"
python web_app.py
```

Truy cập `http://<IP>:5679` trên trình duyệt.
