package com.morfylabs.syntramobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Casca do Syntra Mobile: acha o Syntra do PC na rede local e abre a página que ele mesmo serve.
 * Toda a tela de controle vem do PC, então ela acompanha as atualizações do Syntra sem novo APK.
 */
public class MainActivity extends Activity {
    private static final int PORT = 37900;
    private static final int BG = 0xFF0A0B1E, CARD = 0xFF151833, TEXT = 0xFFEAF2FF, MUTED = 0xFF9AA6C8;
    private static final int CYAN = 0xFF5FE1FF, VIOLET = 0xFF8B5CF6;
    private static final Pattern ADDRESS = Pattern.compile("^([A-Za-z0-9.-]+?)(?::(\\d{1,5}))?$");

    private final Handler ui = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;
    private FrameLayout root;
    private WebView web;
    private EditText address;
    private TextView status;
    private LinearLayout found;
    private ExecutorService search;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("syntra", MODE_PRIVATE);
        root = new FrameLayout(this);
        root.setBackgroundColor(BG);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            pad(v, insets);
            return insets;
        });
        setContentView(root);
        String saved = prefs.getString("address", "");
        if (saved.isEmpty()) {
            showSetup("");
        } else {
            connect(saved);
        }
    }

    @SuppressWarnings("deprecation")
    private static void pad(View v, WindowInsets insets) {
        if (Build.VERSION.SDK_INT >= 30) {
            Insets i = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime()
                    | WindowInsets.Type.displayCutout());
            v.setPadding(i.left, i.top, i.right, i.bottom);
        } else {
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
        }
    }

    // ---- conexão ---------------------------------------------------------

    /** "192.168.0.10" ou "nome.local:porta" -> "host:porta"; null se não for um endereço da rede local. */
    static String normalize(String typed) {
        String s = typed.trim();
        if (s.startsWith("http://")) s = s.substring(7);
        int slash = s.indexOf('/');
        if (slash >= 0) s = s.substring(0, slash);
        Matcher m = ADDRESS.matcher(s);
        if (!m.matches() || !isLocal(m.group(1))) return null;
        int port = m.group(2) == null ? PORT : Integer.parseInt(m.group(2));
        return port > 0 && port < 65536 ? m.group(1) + ":" + port : null;
    }

    /** Só rede local: o PIN não pode ir parar na internet por um endereço digitado errado. */
    private static boolean isLocal(String host) {
        if (host.matches("\\d{1,3}(\\.\\d{1,3}){3}")) {
            String[] p = host.split("\\.");
            int a = Integer.parseInt(p[0]), b = Integer.parseInt(p[1]);
            return a == 10 || (a == 172 && b >= 16 && b <= 31) || (a == 192 && b == 168) || (a == 169 && b == 254);
        }
        return host.endsWith(".local") || !host.contains(".");
    }

    private void connect(String hostAndPort) {
        stopSearch();
        final String origin = "http://" + hostAndPort;
        root.removeAllViews();
        destroyWeb();
        web = new WebView(this);
        web.setBackgroundColor(BG);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);  // a chave do celular depois do PIN
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        // a página usa a barra de matiz no lugar do seletor de cor, que a WebView pode não abrir
        settings.setUserAgentString(settings.getUserAgentString() + " SyntraMobileApp");
        web.setWebViewClient(new WebViewClient() {
            private boolean failed;

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return !request.getUrl().toString().startsWith(origin + "/");  // não sai do PC escolhido
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame() && view == web) {
                    failed = true;
                    showSetup("Não consegui falar com o PC em " + hostAndPort + ".\nConfira se o Syntra está aberto, "
                            + "o Syntra Mobile ligado e o celular no mesmo Wi-Fi.");
                }
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (!failed && url.startsWith(origin + "/")) {
                    prefs.edit().putString("address", hostAndPort).apply();
                }
            }
        });
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        web.loadUrl(origin + "/");
    }

    private void destroyWeb() {
        if (web != null) {
            final WebView old = web;
            web = null;
            ui.post(old::destroy);  // pode ser chamado de dentro de um aviso da própria WebView
        }
    }

    // ---- tela de conexão -------------------------------------------------

    private void showSetup(String message) {
        stopSearch();
        destroyWeb();
        root.removeAllViews();

        ScrollView scroll = new ScrollView(this);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(24), dp(32), dp(24), dp(32));
        scroll.addView(box, new ViewGroup.LayoutParams(-1, -2));

        ImageView icon = new ImageView(this);
        icon.setImageResource(getApplicationInfo().icon);
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(dp(84), dp(84));
        size.gravity = Gravity.CENTER_HORIZONTAL;
        box.addView(icon, size);

        TextView title = text("Syntra Mobile", 24, TEXT);
        title.setGravity(Gravity.CENTER);
        add(box, title, 12);
        TextView help = text("No PC, abra o Syntra em Ajustes > Integrações e ligue o Syntra Mobile. "
                + "O celular precisa estar no mesmo Wi-Fi.", 14, MUTED);
        help.setGravity(Gravity.CENTER);
        add(box, help, 8);

        add(box, button("Procurar o PC", true, v -> startSearch()), 24);
        found = new LinearLayout(this);
        found.setOrientation(LinearLayout.VERTICAL);
        add(box, found, 0);

        add(box, text("Ou digite o endereço que aparece no PC", 13, MUTED), 20);
        address = new EditText(this);
        address.setHint("192.168.0.10");
        address.setSingleLine(true);
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        address.setTextColor(TEXT);
        address.setHintTextColor(MUTED);
        address.setBackground(rounded(CARD, CARD));
        address.setPadding(dp(14), dp(12), dp(14), dp(12));
        address.setText(prefs.getString("address", "").replace(":" + PORT, ""));
        add(box, address, 6);
        add(box, button("Conectar", false, v -> {
            String target = normalize(address.getText().toString());
            if (target == null) {
                status.setText("Endereço inválido: use o número que aparece no PC, como 192.168.0.10.");
            } else {
                connect(target);
            }
        }), 10);

        status = text(message, 14, CYAN);
        status.setGravity(Gravity.CENTER);
        add(box, status, 16);
        root.addView(scroll, new FrameLayout.LayoutParams(-1, -1));
    }

    private TextView text(String value, int sp, int color) {
        TextView t = new TextView(this);
        t.setText(value);
        t.setTextSize(sp);
        t.setTextColor(color);
        return t;
    }

    private TextView button(String label, boolean accent, View.OnClickListener click) {
        TextView b = text(label, 16, accent ? Color.WHITE : TEXT);
        b.setGravity(Gravity.CENTER);
        b.setPadding(dp(16), dp(14), dp(16), dp(14));
        b.setBackground(accent ? rounded(CYAN, VIOLET) : rounded(CARD, CARD));
        b.setClickable(true);
        b.setFocusable(true);
        b.setOnClickListener(click);
        return b;
    }

    private GradientDrawable rounded(int from, int to) {
        GradientDrawable d = new GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT, new int[]{from, to});
        d.setCornerRadius(dp(14));
        return d;
    }

    private void add(LinearLayout box, View view, int top) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.topMargin = dp(top);
        box.addView(view, p);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    // ---- busca na rede ---------------------------------------------------

    /** Endereços IPv4 do Wi-Fi/cabo do celular (nunca os dos dados móveis). */
    private static List<String> ownAddresses() {
        List<String> out = new ArrayList<>();
        try {
            for (NetworkInterface net : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                String name = net.getName();
                if (!net.isUp() || !(name.startsWith("wlan") || name.startsWith("eth") || name.startsWith("ap")
                        || name.startsWith("swlan"))) {
                    continue;
                }
                for (InetAddress a : Collections.list(net.getInetAddresses())) {
                    if (a instanceof Inet4Address && isLocal(a.getHostAddress())) out.add(a.getHostAddress());
                }
            }
        } catch (Exception ignored) {
            // sem lista de interfaces: a pessoa digita o endereço
        }
        return out;
    }

    private static boolean isSyntra(String host) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL("http://" + host + ":" + PORT + "/manifest.webmanifest").openConnection();
            c.setConnectTimeout(700);
            c.setReadTimeout(1500);
            c.setInstanceFollowRedirects(false);
            if (c.getResponseCode() != 200) return false;
            try (BufferedReader in = new BufferedReader(
                    new InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8))) {
                StringBuilder body = new StringBuilder();
                String line;
                while ((line = in.readLine()) != null && body.length() < 4000) body.append(line);
                return body.indexOf("Syntra Mobile") >= 0;
            }
        } catch (Exception e) {
            return false;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    private void startSearch() {
        stopSearch();
        found.removeAllViews();
        Set<String> targets = new LinkedHashSet<>();
        for (String own : ownAddresses()) {
            String base = own.substring(0, own.lastIndexOf('.') + 1);
            for (int i = 1; i < 255; i++) {
                if (!(base + i).equals(own)) targets.add(base + i);
            }
        }
        if (targets.isEmpty()) {
            status.setText("O celular não está no Wi-Fi. Conecte na mesma rede do PC.");
            return;
        }
        status.setText("Procurando o PC…");
        final ExecutorService pool = Executors.newFixedThreadPool(32);
        search = pool;
        final LinearLayout list = found;
        final TextView note = status;
        for (String host : targets) {
            pool.execute(() -> {
                if (isSyntra(host)) {
                    ui.post(() -> {
                        if (search == pool) add(list, button("Conectar em " + host, true, v -> connect(host + ":" + PORT)), 10);
                    });
                }
            });
        }
        pool.shutdown();
        new Thread(() -> {
            try {
                pool.awaitTermination(30, TimeUnit.SECONDS);
            } catch (InterruptedException ignored) {
                return;
            }
            ui.post(() -> {
                if (search == pool) {
                    note.setText(list.getChildCount() > 0 ? "" : "Não achei o PC. Confira se o Syntra Mobile está "
                            + "ligado no PC ou digite o endereço.");
                }
            });
        }).start();
    }

    private void stopSearch() {
        if (search != null) {
            search.shutdownNow();
            search = null;
        }
    }

    // ---- sistema ---------------------------------------------------------

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (web == null) {
            super.onBackPressed();
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Syntra Mobile")
                .setMessage("Sair do app ou escolher outro PC?")
                .setPositiveButton("Sair", (d, w) -> finish())
                .setNeutralButton("Trocar de PC", (d, w) -> showSetup(""))
                .setNegativeButton("Voltar", null)
                .show();
    }

    @Override
    protected void onPause() {
        if (web != null) web.onPause();  // para de pedir a tela do PC em segundo plano
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.onResume();
    }

    @Override
    protected void onDestroy() {
        stopSearch();
        if (web != null) web.destroy();
        super.onDestroy();
    }
}
