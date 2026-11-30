import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:speech_to_text/speech_to_text.dart' as stt;

void main() {
  runApp(const HunonicIrApp());
}

class HunonicIrApp extends StatelessWidget {
  const HunonicIrApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Home Assistant — Hunonic',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        useMaterial3: true,
        brightness: Brightness.light,
        scaffoldBackgroundColor: const Color(0xFFF5F5F5),
        colorScheme: ColorScheme.fromSeed(
          seedColor: const Color(0xFF03A9F4),
          primary: const Color(0xFF03A9F4),
        ),
        appBarTheme: const AppBarTheme(
          backgroundColor: Color(0xFF03A9F4),
          foregroundColor: Colors.white,
          elevation: 2,
        ),
        cardTheme: CardTheme(
          color: Colors.white,
          elevation: 1,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(12),
            side: const BorderSide(color: Color(0xFFE0E0E0)),
          ),
        ),
      ),
      home: const HomeDashboardPage(),
    );
  }
}

class HomeDashboardPage extends StatefulWidget {
  const HomeDashboardPage({super.key});

  @override
  State<HomeDashboardPage> createState() => _HomeDashboardPageState();
}

class _HomeDashboardPageState extends State<HomeDashboardPage> {
  static const String defaultServerUrl = 'http://192.168.40.133:5679';

  String _serverUrl = defaultServerUrl;
  int _tabIndex = 0;
  bool _mqttConnected = false;
  String _userName = '';
  Map<String, dynamic> _ac = {
    'name': 'Điều hòa DAIKIN_152',
    'power': 0,
    'temp': 25,
    'mode': 2,
    'fan': 1,
    'swingv': 15,
    'temp_min': 16,
    'temp_max': 30,
    'modes': [
      {'name': 'auto', 'code': 10},
      {'name': 'dry', 'code': 1},
      {'name': 'cool', 'code': 2},
      {'name': 'fan', 'code': 4},
      {'name': 'heat', 'code': 8},
    ],
    'fans': [
      {'name': 'auto', 'code': 1},
      {'name': 'min', 'code': 4},
      {'name': 'med', 'code': 3},
      {'name': 'high', 'code': 2},
    ],
    'swings': [
      {'name': 'auto', 'code': 15},
      {'name': 'off', 'code': 0},
    ],
  };
  List<dynamic> _devices = [];
  List<dynamic> _logs = [];

  final stt.SpeechToText _speech = stt.SpeechToText();
  bool _speechReady = false;
  bool _isListening = false;
  String _lastVoiceText = '';
  Timer? _pollTimer;

  @override
  void initState() {
    super.initState();
    _init();
  }

  Future<void> _init() async {
    final prefs = await SharedPreferences.getInstance();
    final saved = prefs.getString('server_url');
    if (saved != null && saved.isNotEmpty) {
      _serverUrl = saved;
    }
    _speechReady = await _speech.initialize(
      onStatus: (status) {
        if (status == 'done' || status == 'notListening') {
          if (mounted) setState(() => _isListening = false);
        }
      },
      onError: (_) {
        if (mounted) setState(() => _isListening = false);
      },
    );
    await _fetchState();
    _pollTimer = Timer.periodic(const Duration(seconds: 2), (_) => _fetchState());
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    _speech.stop();
    super.dispose();
  }

  Future<void> _fetchState() async {
    try {
      final res = await http
          .get(Uri.parse('$_serverUrl/api/state'))
          .timeout(const Duration(seconds: 4));
      if (res.statusCode == 200) {
        final data = jsonDecode(res.body) as Map<String, dynamic>;
        if (!mounted) return;
        setState(() {
          _mqttConnected = data['mqtt_connected'] == true;
          _userName = (data['user_name'] ?? '').toString();
          _ac = (data['ac'] as Map<String, dynamic>?) ?? _ac;
          _devices = (data['devices'] as List<dynamic>?) ?? [];
          _logs = (data['logs'] as List<dynamic>?) ?? [];
        });
      }
    } catch (_) {
      if (mounted) setState(() => _mqttConnected = false);
    }
  }

  Future<void> _sendControl(Map<String, dynamic> patch) async {
    try {
      await http.post(
        Uri.parse('$_serverUrl/api/control'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode(patch),
      );
      await _fetchState();
    } catch (e) {
      _showSnack('Lỗi kết nối server: $e');
    }
  }

  Future<void> _sendVoiceText(String text) async {
    try {
      final res = await http.post(
        Uri.parse('$_serverUrl/api/voice-text'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'text': text}),
      );
      final data = jsonDecode(res.body) as Map<String, dynamic>;
      if (data['ok'] == true) {
        _showSnack('Đã thực thi: "$text"');
      } else {
        _showSnack(data['error']?.toString() ?? 'Không hiểu lệnh: "$text"');
      }
      await _fetchState();
    } catch (e) {
      _showSnack('Lỗi gửi lệnh thoại: $e');
    }
  }

  Future<void> _toggleListen() async {
    if (!_speechReady) {
      _showSnack('Thiết bị chưa cấp quyền Micro hoặc chưa hỗ trợ nhận diện giọng nói.');
      return;
    }
    if (_isListening) {
      await _speech.stop();
      setState(() => _isListening = false);
      return;
    }
    setState(() {
      _isListening = true;
      _lastVoiceText = '';
    });
    await _speech.listen(
      localeId: 'vi_VN',
      listenMode: stt.ListenMode.confirmation,
      onResult: (result) {
        setState(() => _lastVoiceText = result.recognizedWords);
        if (result.finalResult && result.recognizedWords.trim().isNotEmpty) {
          setState(() => _isListening = false);
          _sendVoiceText(result.recognizedWords.trim());
        }
      },
    );
  }

  void _showSnack(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  Future<void> _openServerSettings() async {
    final ctrl = TextEditingController(text: _serverUrl);
    final updated = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Địa chỉ Server'),
        content: TextField(
          controller: ctrl,
          decoration: const InputDecoration(
            labelText: 'URL (VD: http://192.168.40.133:5679)',
            border: OutlineInputBorder(),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Hủy')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctrl.text.trim()), child: const Text('Lưu')),
        ],
      ),
    );
    if (updated != null && updated.isNotEmpty) {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('server_url', updated);
      setState(() => _serverUrl = updated);
      await _fetchState();
    }
  }

  String _findName(List<dynamic> items, int code) {
    for (final item in items) {
      if (item['code'] == code) return item['name'].toString().toUpperCase();
    }
    return code.toString();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Home Assistant — Hunonic'),
        actions: [
          Padding(
            padding: const EdgeInsets.only(right: 6),
            child: Chip(
              backgroundColor: Colors.white24,
              side: BorderSide.none,
              label: Text(
                _mqttConnected ? 'MQTT Online' : 'Offline',
                style: const TextStyle(color: Colors.white, fontSize: 12),
              ),
              avatar: Icon(
                Icons.circle,
                size: 10,
                color: _mqttConnected ? const Color(0xFF69F0AE) : Colors.redAccent,
              ),
            ),
          ),
          IconButton(
            icon: const Icon(Icons.settings),
            onPressed: _openServerSettings,
            tooltip: 'Cấu hình Server',
          ),
        ],
      ),
      body: IndexedStack(
        index: _tabIndex,
        children: [
          _buildOverviewPage(),
          _buildDevicesPage(),
          _buildLogsPage(),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _toggleListen,
        backgroundColor: _isListening ? Colors.red : const Color(0xFF03A9F4),
        foregroundColor: Colors.white,
        icon: Icon(_isListening ? Icons.mic_off : Icons.mic),
        label: Text(_isListening ? 'Đang nghe...' : 'Nói lệnh'),
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tabIndex,
        onDestinationSelected: (idx) => setState(() => _tabIndex = idx),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.ac_unit), label: 'Tổng quan'),
          NavigationDestination(icon: Icon(Icons.devices), label: 'Thiết bị'),
          NavigationDestination(icon: Icon(Icons.receipt_long), label: 'Nhật ký MQTT'),
        ],
      ),
    );
  }

  Widget _buildOverviewPage() {
    final isOn = (_ac['power'] ?? 0) == 1;
    final temp = (_ac['temp'] ?? 25) as int;
    final tempMin = (_ac['temp_min'] ?? 16) as int;
    final tempMax = (_ac['temp_max'] ?? 30) as int;
    final modes = (_ac['modes'] as List<dynamic>?) ?? [];
    final fans = (_ac['fans'] as List<dynamic>?) ?? [];
    final swings = (_ac['swings'] as List<dynamic>?) ?? [];

    return RefreshIndicator(
      onRefresh: _fetchState,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 90),
        children: [
          if (_lastVoiceText.isNotEmpty)
            Card(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Text('Giọng nói: "$_lastVoiceText"'),
              ),
            ),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(18),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            (_ac['name'] ?? 'Điều hòa').toString(),
                            style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w600),
                          ),
                          Text(
                            'Tài khoản: ${_userName.isEmpty ? "..." : _userName}',
                            style: const TextStyle(fontSize: 12, color: Color(0xFF727272)),
                          ),
                        ],
                      ),
                      Chip(
                        backgroundColor: isOn ? const Color(0xFFE8F5E9) : const Color(0xFFEEEEEE),
                        label: Text(
                          isOn ? 'Đang bật' : 'Đã tắt',
                          style: TextStyle(
                            color: isOn ? const Color(0xFF2E7D32) : const Color(0xFF727272),
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 20),
                  Center(
                    child: Container(
                      width: 190,
                      height: 190,
                      decoration: BoxDecoration(
                        shape: BoxShape.circle,
                        color: isOn ? const Color(0xFFF0F9FF) : const Color(0xFFFAFAFA),
                        border: Border.all(
                          color: isOn ? const Color(0xFF03A9F4) : const Color(0xFFE0E0E0),
                          width: 10,
                        ),
                      ),
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Text(
                            isOn ? _findName(modes, _ac['mode'] as int) : 'ĐÃ TẮT',
                            style: TextStyle(
                              fontSize: 12,
                              fontWeight: FontWeight.w600,
                              color: isOn ? const Color(0xFF0288D1) : const Color(0xFF727272),
                            ),
                          ),
                          Text(
                            '$temp°C',
                            style: const TextStyle(fontSize: 44, fontWeight: FontWeight.w400),
                          ),
                          Text(
                            isOn ? 'Quạt: ${_findName(fans, _ac['fan'] as int)}' : 'Nhấn Bật để chạy',
                            style: const TextStyle(fontSize: 12, color: Color(0xFF727272)),
                          ),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),
                  Row(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      IconButton.outlined(
                        onPressed: () => _sendControl({
                          'temp': (temp - 1).clamp(tempMin, tempMax),
                          'power': 1,
                        }),
                        icon: const Icon(Icons.remove),
                      ),
                      const SizedBox(width: 12),
                      FilledButton(
                        style: FilledButton.styleFrom(
                          backgroundColor: isOn ? const Color(0xFFFFEBEE) : const Color(0xFFE8F5E9),
                          foregroundColor: isOn ? const Color(0xFFC62828) : const Color(0xFF2E7D32),
                        ),
                        onPressed: () => _sendControl({'power': isOn ? 0 : 1}),
                        child: Text(isOn ? 'TẮT ĐIỀU HÒA' : 'BẬT ĐIỀU HÒA'),
                      ),
                      const SizedBox(width: 12),
                      IconButton.outlined(
                        onPressed: () => _sendControl({
                          'temp': (temp + 1).clamp(tempMin, tempMax),
                          'power': 1,
                        }),
                        icon: const Icon(Icons.add),
                      ),
                    ],
                  ),
                  const SizedBox(height: 18),
                  const Text('CHẾ ĐỘ (MODE)', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Color(0xFF727272))),
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: modes.map((m) {
                      final selected = m['code'] == _ac['mode'];
                      return ChoiceChip(
                        label: Text(m['name'].toString().toUpperCase()),
                        selected: selected,
                        onSelected: (_) => _sendControl({'mode': m['code']}),
                      );
                    }).toList(),
                  ),
                  const SizedBox(height: 14),
                  const Text('TỐC ĐỘ QUẠT (FAN)', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Color(0xFF727272))),
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: fans.map((f) {
                      final selected = f['code'] == _ac['fan'];
                      return ChoiceChip(
                        label: Text(f['name'].toString().toUpperCase()),
                        selected: selected,
                        onSelected: (_) => _sendControl({'fan': f['code']}),
                      );
                    }).toList(),
                  ),
                  const SizedBox(height: 14),
                  const Text('ĐẢO GIÓ (SWING)', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Color(0xFF727272))),
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: swings.map((s) {
                      final selected = s['code'] == _ac['swingv'];
                      return ChoiceChip(
                        label: Text(s['name'].toString().toUpperCase()),
                        selected: selected,
                        onSelected: (_) => _sendControl({'swingv': s['code']}),
                      );
                    }).toList(),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildDevicesPage() {
    return ListView.builder(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 90),
      itemCount: _devices.length,
      itemBuilder: (_, idx) {
        final d = _devices[idx] as Map<String, dynamic>;
        final online = d['state'].toString() == '1';
        return Card(
          child: ListTile(
            leading: Icon(
              d['root_type'] == 'irwifiv2' ? Icons.router : Icons.ac_unit,
              color: const Color(0xFF03A9F4),
            ),
            title: Text(d['name'].toString(), style: const TextStyle(fontWeight: FontWeight.w600)),
            subtitle: Text('${d['root_type']} · ${d['root_id']}'),
            trailing: Chip(
              backgroundColor: online ? const Color(0xFFE8F5E9) : const Color(0xFFEEEEEE),
              label: Text(
                online ? 'Online' : 'Offline',
                style: TextStyle(color: online ? const Color(0xFF2E7D32) : const Color(0xFF727272)),
              ),
            ),
          ),
        );
      },
    );
  }

  Widget _buildLogsPage() {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 90),
      child: Card(
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: ListView.builder(
            itemCount: _logs.length,
            itemBuilder: (_, idx) => Padding(
              padding: const EdgeInsets.symmetric(vertical: 3),
              child: Text(
                _logs[idx].toString(),
                style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
