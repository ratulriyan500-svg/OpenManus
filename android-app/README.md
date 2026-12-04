# OpenManus App

A tiny Android app that opens Ratul's OpenManus chat page (running in his
GitHub Codespace) as a standalone app — no browser needed.

- The app is a secure WebView wrapper around the Codespace chat page.
- GitHub sign-in, the Codespace wake page and the chat all stay inside the app.
- Wake/sleep of the Codespace itself is handled from the separate agent
  switch page.
- The APK is built by GitHub Actions on every push and attached to the
  v1.0 release.
