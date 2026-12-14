package com.volunteer.sniper;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.ContentValues;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.text.InputType;
import android.text.TextUtils;
import android.util.Base64;
import android.view.Gravity;
import android.view.Menu;
import android.view.MenuItem;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.InputMethodManager;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.Toast;

import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;

/**
 * 志愿突击 · Android 客户端（原生 WebView 壳）
 * 连接电脑上的可视化控制台（gui/server.py），手机端负责遥控与监控。
 */
public class MainActivity extends Activity {

    /**
     * 默认服务器地址：通用版留空，首次打开会弹出「服务器地址」对话框引导填写。
     * 地址就是你电脑上面板的「设置 → 手机访问」里带 token 的链接，形如 http://192.168.1.100:8788/?token=xxxxxxxx。
     * 如果想把固定地址预置给团队使用，可以在这里填上默认 URL（非空时对话框会多一个「恢复默认」按钮）。
     */
    private static final String DEFAULT_URL = "";
    /** 地址格式示例（仅作提示，不是真实地址）。 */
    private static final String URL_HINT = "http://电脑IP:8788/?token=访问令牌";
    private static final String PREFS = "vs_prefs";
    private static final String KEY_URL = "server_url";
    private static final int REQ_FILE = 1001;
    private static final int MENU_RELOAD = 1;
    private static final int MENU_SERVER = 2;
    private static final int MENU_BROWSER = 3;
    private static final int MENU_HOME = 4;

    private WebView webView;
    private ProgressBar progress;
    private SharedPreferences prefs;
    private String currentUrl;
    private ValueCallback<Uri[]> filePathCallback;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        currentUrl = prefs.getString(KEY_URL, DEFAULT_URL);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#080d17"));

        webView = new WebView(this);
        root.addView(webView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setIndeterminate(true);
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(3));
        lp.gravity = Gravity.TOP;
        progress.setLayoutParams(lp);
        root.addView(progress);

        setContentView(root);

        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(true);
        s.setJavaScriptCanOpenWindowsAutomatically(true);
        s.setSupportMultipleWindows(false);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        s.setUserAgentString(s.getUserAgentString() + " VolunteerSniperApp/1.0");

        webView.setBackgroundColor(Color.parseColor("#080d17"));
        webView.setOverScrollMode(View.OVER_SCROLL_NEVER);
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(webView, true);
        webView.addJavascriptInterface(new Bridge(), "AndroidBridge");

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return handleUrl(request.getUrl().toString());
            }

            @SuppressWarnings("deprecation")
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return handleUrl(url);
            }

            @Override
            public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                progress.setVisibility(View.VISIBLE);
                if (url != null && url.startsWith("http")) {
                    currentUrl = url;
                }
                updateSubtitle();
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                progress.setVisibility(View.GONE);
                CookieManager.getInstance().flush();
                if (url != null && url.startsWith("http")) {
                    view.evaluateJavascript(BLOB_HOOK_JS, null);
                }
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request != null && request.isForMainFrame()) {
                    showOfflinePage();
                }
            }

            @SuppressWarnings("deprecation")
            @Override
            public void onReceivedError(WebView view, int errorCode, String description, String failingUrl) {
                // 仅旧系统走到这里；新系统由上面的方法处理
                if (Build.VERSION.SDK_INT < 23) {
                    showOfflinePage();
                }
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView wv, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                try {
                    Intent intent = params.createIntent();
                    startActivityForResult(intent, REQ_FILE);
                    return true;
                } catch (Exception e) {
                    try {
                        Intent fallback = new Intent(Intent.ACTION_GET_CONTENT);
                        fallback.addCategory(Intent.CATEGORY_OPENABLE);
                        fallback.setType("*/*");
                        startActivityForResult(Intent.createChooser(fallback, "选择图片"), REQ_FILE);
                        return true;
                    } catch (Exception ex) {
                        filePathCallback = null;
                        return false;
                    }
                }
            }

            @Override
            public boolean onJsAlert(WebView view, String url, String message, final android.webkit.JsResult result) {
                new AlertDialog.Builder(MainActivity.this)
                        .setTitle("提示")
                        .setMessage(message)
                        .setPositiveButton("确定", new DialogInterface.OnClickListener() {
                            @Override
                            public void onClick(DialogInterface d, int w) {
                                result.confirm();
                            }
                        })
                        .setOnCancelListener(new DialogInterface.OnCancelListener() {
                            @Override
                            public void onCancel(DialogInterface d) {
                                result.cancel();
                            }
                        })
                        .show();
                return true;
            }

            @Override
            public boolean onJsConfirm(WebView view, String url, String message, final android.webkit.JsResult result) {
                new AlertDialog.Builder(MainActivity.this)
                        .setTitle("请确认")
                        .setMessage(message)
                        .setPositiveButton("确定", new DialogInterface.OnClickListener() {
                            @Override
                            public void onClick(DialogInterface d, int w) {
                                result.confirm();
                            }
                        })
                        .setNegativeButton("取消", new DialogInterface.OnClickListener() {
                            @Override
                            public void onClick(DialogInterface d, int w) {
                                result.cancel();
                            }
                        })
                        .setOnCancelListener(new DialogInterface.OnCancelListener() {
                            @Override
                            public void onCancel(DialogInterface d) {
                                result.cancel();
                            }
                        })
                        .show();
                return true;
            }
        });

        webView.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition,
                                        String mimetype, long contentLength) {
                if (url == null) {
                    return;
                }
                if (url.startsWith("blob:")) {
                    String js = "(async()=>{try{const r=await fetch(" + jsQuote(url) + ");const b=await r.blob();"
                            + "const rd=new FileReader();rd.onloadend=()=>{const s=rd.result;"
                            + "window.AndroidBridge.saveBase64('results.jsonl', s.substring(s.indexOf(',')+1));};"
                            + "rd.readAsDataURL(b);}catch(e){window.AndroidBridge.toast('导出失败: '+e);}})()";
                    webView.evaluateJavascript(js, null);
                    return;
                }
                try {
                    String cookies = CookieManager.getInstance().getCookie(url);
                    String name = URLUtil.guessFileName(url, contentDisposition, mimetype);
                    if (TextUtils.isEmpty(name)) {
                        name = "download.bin";
                    }
                    DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
                    if (cookies != null) {
                        req.addRequestHeader("Cookie", cookies);
                    }
                    req.addRequestHeader("User-Agent", userAgent);
                    req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                    req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
                    DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
                    dm.enqueue(req);
                    toastUi("开始下载：" + name);
                } catch (Exception e) {
                    openExternal(url);
                }
            }
        });

        if (savedInstanceState == null) {
            if (TextUtils.isEmpty(currentUrl)) {
                // 首次打开：先展示离线引导页，再自动弹出服务器地址对话框
                showOfflinePage();
                webView.postDelayed(new Runnable() {
                    @Override
                    public void run() {
                        if (TextUtils.isEmpty(currentUrl)) {
                            showServerDialog();
                        }
                    }
                }, 600);
            } else {
                webView.loadUrl(currentUrl);
            }
        } else {
            webView.restoreState(savedInstanceState);
        }
    }

    /** blob: 链接下载兜底：WebView 里 a[download] + blob 不一定触发系统下载，用 JS 读成 base64 交给原生保存。 */
    private static final String BLOB_HOOK_JS =
            "(function(){if(window.__vsBlobHook)return;window.__vsBlobHook=true;"
                    + "document.addEventListener('click',function(e){"
                    + "var t=e.target;var a=t&&t.closest?t.closest('a[download]'):null;if(!a)return;"
                    + "var h=a.getAttribute('href')||'';if(h.indexOf('blob:')!==0)return;"
                    + "e.preventDefault();var name=a.getAttribute('download')||'download.bin';"
                    + "fetch(h).then(function(r){return r.blob();}).then(function(b){"
                    + "var rd=new FileReader();rd.onloadend=function(){var s=rd.result;"
                    + "AndroidBridge.saveBase64(name,s.substring(s.indexOf(',')+1));};rd.readAsDataURL(b);"
                    + "}).catch(function(err){AndroidBridge.toast('导出失败: '+err);});},true);})();";

    private boolean handleUrl(String url) {
        if (url == null) {
            return false;
        }
        if (url.startsWith("http://") || url.startsWith("https://") || url.startsWith("file:///android_asset/")) {
            return false; // WebView 自己加载
        }
        openExternal(url);
        return true;
    }

    private void openExternal(String url) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (Exception e) {
            toastUi("无法打开链接：" + url);
        }
    }

    private void showOfflinePage() {
        progress.setVisibility(View.GONE);
        webView.loadUrl("file:///android_asset/error.html");
    }

    private void updateSubtitle() {
        String sub = "";
        try {
            Uri u = Uri.parse(currentUrl);
            if (u.getHost() != null) {
                sub = u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : "");
            }
        } catch (Exception ignored) {
        }
        if (getActionBar() != null) {
            getActionBar().setSubtitle(sub);
        }
    }

    private static String jsQuote(String s) {
        return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'";
    }

    private int dp(int v) {
        return Math.round(getResources().getDisplayMetrics().density * v);
    }

    private void toastUi(final String msg) {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                Toast.makeText(MainActivity.this, msg, Toast.LENGTH_SHORT).show();
            }
        });
    }

    private static String normalizeUrl(String raw) {
        String s = raw == null ? "" : raw.trim();
        if (s.isEmpty()) {
            return "";
        }
        if (!s.startsWith("http://") && !s.startsWith("https://")) {
            s = "http://" + s;
        }
        return s;
    }

    private void loadServerUrl(String url) {
        String normalized = normalizeUrl(url);
        if (TextUtils.isEmpty(normalized)) {
            toastUi("请先填写服务器地址（形如 " + URL_HINT + "）");
            showServerDialog();
            return;
        }
        currentUrl = normalized;
        prefs.edit().putString(KEY_URL, currentUrl).apply();
        webView.loadUrl(currentUrl);
    }

    private void showServerDialog() {
        final EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setText(currentUrl);
        input.setSelectAllOnFocus(true);
        input.setHint(URL_HINT);
        int pad = dp(16);
        FrameLayout box = new FrameLayout(this);
        box.setPadding(pad, dp(8), pad, 0);
        box.addView(input, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        AlertDialog.Builder builder = new AlertDialog.Builder(this)
                .setTitle("服务器地址")
                .setMessage("填电脑上控制台的地址（在电脑面板「设置 → 手机访问」里复制，带 token 的完整链接），例如：\n" + URL_HINT)
                .setView(box)
                .setPositiveButton("连接", new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int w) {
                        hideKeyboard(input);
                        loadServerUrl(input.getText().toString());
                    }
                })
                .setNegativeButton("取消", null);
        if (!TextUtils.isEmpty(DEFAULT_URL)) {
            builder.setNeutralButton("恢复默认", new DialogInterface.OnClickListener() {
                @Override
                public void onClick(DialogInterface d, int w) {
                    hideKeyboard(input);
                    loadServerUrl(DEFAULT_URL);
                }
            });
        }
        AlertDialog dlg = builder.create();
        dlg.show();
        input.requestFocus();
        input.postDelayed(new Runnable() {
            @Override
            public void run() {
                InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
                if (imm != null) {
                    imm.showSoftInput(input, InputMethodManager.SHOW_IMPLICIT);
                }
            }
        }, 250);
    }

    private void hideKeyboard(View v) {
        InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
        if (imm != null) {
            imm.hideSoftInputFromWindow(v.getWindowToken(), 0);
        }
    }

    /** 暴露给网页 JS 的原生桥接方法。 */
    public class Bridge {
        @JavascriptInterface
        public void reload() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    if (TextUtils.isEmpty(currentUrl)) {
                        showOfflinePage();
                        showServerDialog();
                    } else {
                        webView.loadUrl(currentUrl);
                    }
                }
            });
        }

        @JavascriptInterface
        public void openSettings() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    showServerDialog();
                }
            });
        }

        @JavascriptInterface
        public void toast(String msg) {
            toastUi(msg);
        }

        @JavascriptInterface
        public String currentUrl() {
            return currentUrl;
        }

        @JavascriptInterface
        public void saveBase64(String name, String base64) {
            try {
                String fileName = TextUtils.isEmpty(name) ? "download.bin" : name.replaceAll("[\\\\/:*?\"<>|]", "_");
                byte[] data = Base64.decode(base64, Base64.DEFAULT);
                String saved;
                if (Build.VERSION.SDK_INT >= 29) {
                    ContentValues cv = new ContentValues();
                    cv.put(MediaStore.MediaColumns.DISPLAY_NAME, fileName);
                    // .json 用 application/json；.jsonl 用 octet-stream，避免 MediaStore 自动追加扩展名变成 results.jsonl.json
                    cv.put(MediaStore.MediaColumns.MIME_TYPE,
                            fileName.endsWith(".json") ? "application/json" : "application/octet-stream");
                    cv.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
                    Uri uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
                    if (uri == null) {
                        throw new IllegalStateException("无法创建下载文件");
                    }
                    OutputStream os = getContentResolver().openOutputStream(uri);
                    os.write(data);
                    os.close();
                    saved = "下载/" + fileName;
                } else {
                    File dir = getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
                    File f = new File(dir, fileName);
                    FileOutputStream fos = new FileOutputStream(f);
                    fos.write(data);
                    fos.close();
                    saved = f.getAbsolutePath();
                }
                toastUi("已导出到 " + saved);
            } catch (Exception e) {
                toastUi("保存失败：" + e.getMessage());
            }
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_FILE) {
            if (filePathCallback == null) {
                super.onActivityResult(requestCode, resultCode, data);
                return;
            }
            Uri[] results = null;
            if (resultCode == RESULT_OK && data != null) {
                if (data.getData() != null) {
                    results = new Uri[]{data.getData()};
                } else if (data.getClipData() != null) {
                    int count = data.getClipData().getItemCount();
                    results = new Uri[count];
                    for (int i = 0; i < count; i++) {
                        results[i] = data.getClipData().getItemAt(i).getUri();
                    }
                }
            }
            filePathCallback.onReceiveValue(results);
            filePathCallback = null;
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public boolean onCreateOptionsMenu(Menu menu) {
        menu.add(Menu.NONE, MENU_RELOAD, 1, "刷新页面");
        menu.add(Menu.NONE, MENU_HOME, 2, "回到控制台首页");
        menu.add(Menu.NONE, MENU_SERVER, 3, "服务器地址…");
        menu.add(Menu.NONE, MENU_BROWSER, 4, "用系统浏览器打开");
        return true;
    }

    @Override
    public boolean onOptionsItemSelected(MenuItem item) {
        switch (item.getItemId()) {
            case MENU_RELOAD:
                webView.reload();
                return true;
            case MENU_HOME:
                loadServerUrl(currentUrl);
                return true;
            case MENU_SERVER:
                showServerDialog();
                return true;
            case MENU_BROWSER:
                if (TextUtils.isEmpty(currentUrl)) {
                    showServerDialog();
                } else {
                    openExternal(currentUrl);
                }
                return true;
            default:
                return super.onOptionsItemSelected(item);
        }
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        if (webView != null) {
            webView.saveState(outState);
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (webView != null) {
            webView.onPause();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (webView != null) {
            webView.onResume();
        }
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.removeJavascriptInterface("AndroidBridge");
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }
}
