# Hunonic IR Flutter App (Android & iOS)

App Flutter điều khiển điều hòa **Hunonic IR Smart Pro** theo giao diện **Home Assistant Light Theme**, hỗ trợ nhận diện giọng nói tiếng Việt (`vi_VN`).

## Build APK trên máy (hoặc tự động qua GitHub Actions)

1. Cài **Flutter SDK** (`https://docs.flutter.dev/get-started/install`).
2. Chạy lệnh trong thư mục `flutter_app`:
   ```bash
   flutter create .
   flutter pub get
   flutter build apk --release
   ```
   File cài đặt Android sẽ nằm ở `build/app/outputs/flutter-apk/app-release.apk`.
3. Trên iPhone (trên máy macOS có Xcode):
   ```bash
   flutter build ios --release
   ```

## Các câu lệnh giọng nói hỗ trợ
- `"Bật điều hòa"` / `"Tắt điều hòa"`
- `"Đặt 24 độ"` / `"Chỉnh 22 độ"` / `"Tăng nhiệt độ"` / `"Giảm nhiệt độ"`
- `"Chế độ làm lạnh"` / `"Hút ẩm"` / `"Chỉ quạt"` / `"Tự động"` / `"Sưởi"`
- `"Quạt mạnh"` / `"Quạt vừa"` / `"Quạt nhẹ"` / `"Quạt tự động"`
- `"Đảo gió"` / `"Tắt đảo gió"`
