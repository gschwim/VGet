import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:vget/auth_controller.dart';
import 'package:vget/main.dart';
import 'package:vget/oidc_tokens.dart';
import 'package:vget/token_store.dart';

void main() {
  testWidgets('signed-out home shows Sign in with Passkey',
      (WidgetTester tester) async {
    SharedPreferences.setMockInitialValues({});
    final auth = AuthController(store: MemoryTokenStore());
    await tester.pumpWidget(VGetApp(auth: auth));
    await tester.pump();
    await tester.pump();

    expect(find.text('Sign in with Passkey'), findsOneWidget);
    expect(find.text('Not signed in'), findsOneWidget);
    expect(find.text('Download'), findsNothing);
  });

  testWidgets('signed-in home renders URL field and Download button',
      (WidgetTester tester) async {
    SharedPreferences.setMockInitialValues({});
    final store = MemoryTokenStore();
    await store.write(OidcTokens(
      accessToken: 'authelia_at_test',
      refreshToken: 'refresh',
      idToken: 'id',
      expiresAt: DateTime.now().toUtc().add(const Duration(hours: 1)),
      email: 'schwim@bitrail.com',
    ));
    final auth = AuthController(store: store);
    await tester.pumpWidget(VGetApp(auth: auth));
    await tester.pump();
    await tester.pump();

    expect(find.text('Paste a link, get the media'), findsOneWidget);
    expect(find.text('Download'), findsOneWidget);
    expect(find.byType(TextField), findsOneWidget);
    expect(find.byIcon(Icons.download), findsOneWidget);
    expect(find.text('schwim@bitrail.com'), findsOneWidget);
    expect(find.byTooltip('Sign out'), findsOneWidget);
  });
}
