import 'package:flutter/material.dart';

import 'app_state.dart';
import 'ui/common.dart';
import 'ui/home_screen.dart';
import 'ui/pair_screen.dart';

void main() => runApp(const NovaApp());

class NovaApp extends StatefulWidget {
  const NovaApp({super.key});
  @override
  State<NovaApp> createState() => _NovaAppState();
}

class _NovaAppState extends State<NovaApp> {
  final AppState state = AppState();

  @override
  void initState() {
    super.initState();
    state.init();
  }

  @override
  void dispose() {
    state.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Nova',
      debugShowCheckedModeBanner: false,
      theme: novaTheme(),
      builder: (context, child) => NovaBackground(child: child!),
      home: ListenableBuilder(
        listenable: state,
        builder: (context, _) {
          if (!state.ready)
            return const Scaffold(
              body: Center(child: CircularProgressIndicator()),
            );
          return state.paired
              ? HomeScreen(state: state)
              : PairScreen(state: state);
        },
      ),
    );
  }
}
