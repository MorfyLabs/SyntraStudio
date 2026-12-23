package com.morfylabs.syntramobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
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

/**
 * Casca do Syntra Mobile: acha o Syntra do PC na rede local e abre a página que ele mesmo serve.
 * Toda a tela de controle vem do PC, então ela acompanha as atualizações do Syntra sem novo APK.
 */
public class MainActivity extends Activity {
    private static final int BG = 0xFF0A0B1E, CARD = 0xFF151833, TEXT = 0xFFEAF2FF, MUTED = 0xFF9AA6C8;
    private static final int CYAN = 0xFF5FE1FF, VIOLET = 0xFF8B5CF6;
    private static final int ASK_CAMERA = 1;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;
    private FrameLayout root;
    private WebView web;
    private EditText address;
    private TextView status;
    private LinearLayout found;
    private ExecutorService search;
    private Scanner scanner;
    private Updater updater;
    private int attempt;  // invalida uma conferência de endereço que ficou para trás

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
        updater = new Updater(this);
        if (!openLink(getIntent())) {
            String saved = prefs.getString("address", "");
            if (saved.isEmpty()) {
                showSetup("", true, "");
            } else {
                reconnect(saved);
            }
        }
        updater.check(false);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        openLink(intent);
    }

    /** syntra://pair?h=192.168.0.10:37900&p=123456 (QR code lido pela câmera do celular). */
    private boolean openLink(Intent intent) {
        Uri link = intent == null ? null : intent.getData();
        if (link == null || !"syntra".equals(link.getScheme()) || !"pair".equals(link.getHost())) return false;
        String host = Net.normalize(link.getQueryParameter("h"));
        String pin = link.getQueryParameter("p");
        intent.setData(null);  // girar ou reabrir o app não repete o pareamento
        if (host == null || pin == null || !pin.matches("\\d{6}")) return false;
        String saved = prefs.getString("address", "");
        if (saved.isEmpty() || saved.equals(host)) {
            connect(host, pin);
        } else {  // um link qualquer não troca o PC sozinho
            if (web == null) reconnect(saved);
            new AlertDialog.Builder(this)
                    .setTitle("Syntra Mobile")
                    .setMessage("Conectar a outro PC, em " + host + "?")
                    .setPositiveButton("Conectar", (d, w) -> connect(host, pin))
                    .setNegativeButton("Cancelar", null)
                    .show();
        }
        return true;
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

    /** Endereço já usado: confere antes, para não ficar parado se o PC mudou de número. */
    private void reconnect(String hostAndPort) {
        stopSearch();
        destroyWeb();
        root.removeAllViews();
        TextView wait = text("Conectando ao PC…", 16, MUTED);
        wait.setGravity(Gravity.CENTER);
        root.addView(wait, new FrameLayout.LayoutParams(-1, -1));
        final int mine = ++attempt;
        new Thread(() -> {
            boolean ok = isSyntra(hostAndPort, 3000);
            ui.post(() -> {
                if (mine != attempt || isDestroyed()) return;
                if (ok) {
                    connect(hostAndPort, "");
                } else {
                    showSetup(unreachable(hostAndPort), true, hostAndPort);
                }
            });
        }).start();
    }

    private static String unreachable(String hostAndPort) {
        return "Não consegui falar com o PC em " + hostAndPort + ".\nConfira se o Syntra está aberto, "
                + "o Syntra Mobile ligado e o celular no mesmo Wi-Fi.";
    }

    private void connect(String hostAndPort, String pin) {
        attempt++;
        stopSearch();
        closeScanner();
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
        // a página usa a barra de matiz no lugar do seletor de cor e, com a versão, mostra Ler QR e Atualizar
        settings.setUserAgentString(settings.getUserAgentString() + " SyntraMobileApp/" + updater.version());
        web.setWebViewClient(new WebViewClient() {
            private boolean failed;

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                String url = request.getUrl().toString();
                if (url.startsWith("syntra://scan")) {
                    openScanner();
                    return true;
                }
                if (url.startsWith("syntra://update")) {
                    updater.check(true);
                    return true;
                }
                return !url.startsWith(origin + "/");  // não sai do PC escolhido
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame() && view == web) {
                    failed = true;
                    showSetup(unreachable(hostAndPort), true, hostAndPort);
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
        web.loadUrl(origin + "/" + (pin.isEmpty() ? "" : "#pin=" + pin));
    }

    private void destroyWeb() {
        if (web != null) {
            final WebView old = web;
            web = null;
            ui.post(old::destroy);  // pode ser chamado de dentro de um aviso da própria WebView
        }
    }

    // ---- QR code ---------------------------------------------------------

    private void openScanner() {
        if (checkSelfPermission(android.Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{android.Manifest.permission.CAMERA}, ASK_CAMERA);
            return;
        }
        if (scanner != null) return;
        attempt++;
        stopSearch();  // a busca não pode trocar de tela no meio da leitura
        scanner = new Scanner(this, code -> {
            String[] pc = Net.parseQr(code);
            if (pc != null) connect(pc[0], pc[1]);
            return pc != null;
        }, () -> {
            closeScanner();
            if (web == null) showSetup("", false, "");
        });
        root.addView(scanner, new FrameLayout.LayoutParams(-1, -1));
    }

    private void closeScanner() {
        if (scanner != null) {
            scanner.close();
            root.removeView(scanner);
            scanner = null;
        }
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        if (code != ASK_CAMERA) return;
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
            openScanner();
        } else {
            android.widget.Toast.makeText(this, "Sem a câmera não dá para ler o QR code.",
                    android.widget.Toast.LENGTH_LONG).show();
        }
    }

    // ---- tela de conexão -------------------------------------------------

    /** {@code auto}: procura sozinho e conecta se achar um PC só (menos o que acabou de falhar). */
    private void showSetup(String message, boolean auto, String failed) {
        attempt++;
        stopSearch();
        closeScanner();
        destroyWeb();
        root.removeAllViews();

        ScrollView scroll = new ScrollView(this);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(24), dp(32), dp(24), dp(32));
        scroll.addView(box, new ViewGroup.LayoutParams(-1, -2));

        ImageView icon = new ImageView(this);
        icon.setImageResource(getResources().getIdentifier("logo", "drawable", getPackageName()));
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

        add(box, button("Ler o QR code do PC", true, v -> openScanner()), 24);
        add(box, button("Procurar o PC", false, v -> startSearch(false, "")), 10);
        found = new LinearLayout(this);
        found.setOrientation(LinearLayout.VERTICAL);
        add(box, found, 0);

        status = text(message, 14, CYAN);
        status.setGravity(Gravity.CENTER);
        add(box, status, 14);

        add(box, text("Ou digite o endereço que aparece no PC", 13, MUTED), 20);
        address = new EditText(this);
        address.setHint("192.168.0.10");
        address.setSingleLine(true);
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        address.setTextColor(TEXT);
        address.setHintTextColor(MUTED);
        address.setBackground(rounded(CARD, CARD));
        address.setPadding(dp(14), dp(12), dp(14), dp(12));
        address.setText(prefs.getString("address", "").replace(":" + Net.PORT, ""));
        add(box, address, 6);
        add(box, button("Conectar", false, v -> {
            String target = Net.normalize(address.getText().toString());
            if (target == null) {
                status.setText("Endereço inválido: use o número que aparece no PC, como 192.168.0.10.");
            } else {
                connect(target, "");
            }
        }), 10);

        TextView version = text("Versão " + updater.version() + " · Procurar atualização", 12, MUTED);
        version.setGravity(Gravity.CENTER);
        version.setPadding(0, dp(10), 0, dp(10));
        version.setOnClickListener(v -> updater.check(true));
        add(box, version, 18);
        root.addView(scroll, new FrameLayout.LayoutParams(-1, -1));
        if (auto) startSearch(true, failed);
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
                    if (a instanceof Inet4Address && Net.isLocal(a.getHostAddress())) out.add(a.getHostAddress());
                }
            }
        } catch (Exception ignored) {
            // sem lista de interfaces: a pessoa digita o endereço
        }
        return out;
    }

    private static boolean isSyntra(String hostAndPort, int timeout) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL("http://" + hostAndPort + "/manifest.webmanifest").openConnection();
            c.setConnectTimeout(timeout);
            c.setReadTimeout(timeout * 2);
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

    private void startSearch(boolean auto, String failed) {
        stopSearch();
        found.removeAllViews();
        Set<String> targets = new LinkedHashSet<>();
        for (String own : ownAddresses()) {
            String base = own.substring(0, own.lastIndexOf('.') + 1);
            for (int i = 1; i < 255; i++) {
                if (!(base + i).equals(own)) targets.add(base + i + ":" + Net.PORT);
            }
        }
        final String before = status.getText().toString();
        if (targets.isEmpty()) {
            status.setText("O celular não está no Wi-Fi. Conecte na mesma rede do PC.");
            return;
        }
        status.setText(before.isEmpty() || !auto ? "Procurando o PC…" : before + "\n\nProcurando o PC…");
        final ExecutorService pool = Executors.newFixedThreadPool(32);
        search = pool;
        final LinearLayout list = found;
        final TextView note = status;
        final List<String> pcs = new ArrayList<>();
        for (String target : targets) {
            pool.execute(() -> {
                if (isSyntra(target, 900)) {
                    ui.post(() -> {
                        if (search != pool) return;
                        pcs.add(target);
                        add(list, button("Conectar em " + target.replace(":" + Net.PORT, ""), true,
                                v -> connect(target, "")), 10);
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
                if (search != pool) return;
                // quem está digitando o endereço não é levado para outra tela
                if (auto && pcs.size() == 1 && !pcs.get(0).equals(failed) && !address.hasFocus()) {
                    connect(pcs.get(0), "");
                } else if (pcs.isEmpty()) {
                    note.setText("Não achei o PC. Confira se o Syntra está aberto com o Syntra Mobile ligado, "
                            + "ou leia o QR code.");
                } else {
                    note.setText("");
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
        if (scanner != null) {
            closeScanner();
            if (web == null) showSetup("", false, "");
            return;
        }
        if (web == null) {
            super.onBackPressed();
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Syntra Mobile")
                .setMessage("Sair do app ou escolher outro PC?")
                .setPositiveButton("Sair", (d, w) -> finish())
                .setNeutralButton("Trocar de PC", (d, w) -> showSetup("", false, ""))
                .setNegativeButton("Voltar", null)
                .show();
    }

    @Override
    protected void onPause() {
        if (web != null) web.onPause();
        if (scanner != null) scanner.stop();  // solta a câmera para os outros apps
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.onResume();
        if (scanner != null) scanner.start();
        updater.resume();
    }

    @Override
    protected void onDestroy() {
        stopSearch();
        closeScanner();
        updater.destroy();
        if (web != null) web.destroy();
        super.onDestroy();
    }
}
