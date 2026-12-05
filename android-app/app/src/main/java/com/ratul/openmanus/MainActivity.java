package com.ratul.openmanus;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

public class MainActivity extends Activity {

    private static final String HOME_URL =
        "https://animated-giggle-qv9xq5xqwqv4h9rxr-7860.app.github.dev/";

    private static final String SWITCH_URL =
        "https://ratulriyan500-svg.github.io/agent-switch/";

    private WebView web;
    private ProgressBar bar;
    private LinearLayout wakeScreen;
    private boolean lastLoadFailed = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        web = new WebView(this);
        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(100);

        android.widget.FrameLayout root = new android.widget.FrameLayout(this);
        root.addView(web, new android.widget.FrameLayout.LayoutParams(
            android.widget.FrameLayout.LayoutParams.MATCH_PARENT,
            android.widget.FrameLayout.LayoutParams.MATCH_PARENT));
        android.widget.FrameLayout.LayoutParams bp = new android.widget.FrameLayout.LayoutParams(
            android.widget.FrameLayout.LayoutParams.MATCH_PARENT, 6);
        root.addView(bar, bp);
        buildWakeScreen();
        root.addView(wakeScreen, new android.widget.FrameLayout.LayoutParams(
            android.widget.FrameLayout.LayoutParams.MATCH_PARENT,
            android.widget.FrameLayout.LayoutParams.MATCH_PARENT));
        setContentView(root);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setSupportZoom(false);

        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(web, true);

        // ask for the microphone up front so the page's voice button works
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1001);
        }

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int progress) {
                bar.setProgress(progress);
                bar.setVisibility(progress >= 100 ? View.GONE : View.VISIBLE);
            }

            @Override
            public void onPermissionRequest(final PermissionRequest request) {
                runOnUiThread(() -> {
                    boolean wantsAudio = false;
                    for (String r : request.getResources()) {
                        if (PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(r)) {
                            wantsAudio = true;
                        }
                    }
                    if (wantsAudio && checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                            == PackageManager.PERMISSION_GRANTED) {
                        request.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
                    } else {
                        request.deny();
                    }
                });
            }
        });

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                String host = request.getUrl().getHost();
                if (host != null && (host.endsWith("github.dev") || host.endsWith("github.com"))) {
                    return false; // stay inside the app (chat page + GitHub sign-in + wake page)
                }
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, request.getUrl()));
                } catch (Exception ignored) { }
                return true;
            }

            @Override
            public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                lastLoadFailed = false;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (lastLoadFailed) {
                    wakeScreen.setVisibility(View.VISIBLE);
                } else {
                    wakeScreen.setVisibility(View.GONE);
                }
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    lastLoadFailed = true;
                    wakeScreen.setVisibility(View.VISIBLE);
                }
            }

            @Override
            public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
                if (request.isForMainFrame() && response.getStatusCode() >= 400) {
                    lastLoadFailed = true;
                    wakeScreen.setVisibility(View.VISIBLE);
                }
            }
        });

        if (savedInstanceState != null) {
            web.restoreState(savedInstanceState);
        } else {
            web.loadUrl(HOME_URL);
        }
    }

    // Friendly screen shown when the Codespace is asleep: the app cannot
    // start the machine itself, so it sends Ratul to his Agent Switch page
    // (which can) and offers a retry once the machine is awake.
    private void buildWakeScreen() {
        int navy = Color.parseColor("#092742");
        int ghost = Color.parseColor("#FEFFFA");
        int pear = Color.parseColor("#D2FF3A");

        wakeScreen = new LinearLayout(this);
        wakeScreen.setOrientation(LinearLayout.VERTICAL);
        wakeScreen.setGravity(Gravity.CENTER);
        wakeScreen.setBackgroundColor(navy);
        wakeScreen.setPadding(56, 56, 56, 56);
        wakeScreen.setVisibility(View.GONE);

        TextView title = new TextView(this);
        title.setText("OPENMANUS IS ASLEEP");
        title.setTextColor(ghost);
        title.setTextSize(24);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setGravity(Gravity.CENTER);
        wakeScreen.addView(title);

        TextView body = new TextView(this);
        body.setText("Its free machine stops after about 30 minutes of no use, "
            + "and this app cannot start it.\n\nOpen your Agent Switch page, "
            + "turn OpenManus ON, wait 1–2 minutes, then come back here and "
            + "tap TRY AGAIN.");
        body.setTextColor(ghost);
        body.setTextSize(16);
        body.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams bodyLp = new LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT);
        bodyLp.setMargins(0, 32, 0, 48);
        wakeScreen.addView(body, bodyLp);

        Button startBtn = new Button(this);
        startBtn.setText("OPEN AGENT SWITCH");
        startBtn.setTextColor(navy);
        startBtn.setTypeface(Typeface.DEFAULT_BOLD);
        startBtn.setBackgroundColor(pear);
        startBtn.setOnClickListener(v -> {
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(SWITCH_URL)));
            } catch (Exception ignored) { }
        });
        LinearLayout.LayoutParams btnLp = new LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT);
        btnLp.setMargins(0, 0, 0, 24);
        wakeScreen.addView(startBtn, btnLp);

        Button retryBtn = new Button(this);
        retryBtn.setText("TRY AGAIN");
        retryBtn.setTextColor(ghost);
        retryBtn.setTypeface(Typeface.DEFAULT_BOLD);
        retryBtn.setBackgroundColor(Color.parseColor("#14507E"));
        retryBtn.setOnClickListener(v -> {
            wakeScreen.setVisibility(View.GONE);
            lastLoadFailed = false;
            web.loadUrl(HOME_URL);
        });
        wakeScreen.addView(retryBtn, new LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT));
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        web.saveState(outState);
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }
}
