package com.morfylabs.syntramobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.widget.Toast;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * Atualiza o próprio app pelas Releases do GitHub. O Android só aceita instalar por cima um APK assinado com a
 * mesma chave do que está instalado, então um arquivo trocado no caminho é recusado.
 */
final class Updater {
    private static final String ACTION = "com.morfylabs.syntramobile.INSTALL";

    private final Activity activity;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final BroadcastReceiver status = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            installStatus(intent);
        }
    };
    private String waiting;  // versão esperando a permissão de instalar
    private boolean busy;
    private AlertDialog progress;

    Updater(Activity activity) {
        this.activity = activity;
        IntentFilter filter = new IntentFilter(ACTION);
        if (Build.VERSION.SDK_INT >= 33) {
            activity.registerReceiver(status, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            activity.registerReceiver(status, filter);
        }
    }

    String version() {
        try {
            return activity.getPackageManager().getPackageInfo(activity.getPackageName(), 0).versionName;
        } catch (Exception e) {
            return "0";
        }
    }

    /** {@code asked}: a pessoa tocou em procurar, então também avisa quando não há novidade ou falhou. */
    void check(boolean asked) {
        if (busy) return;
        if (asked) toast("Procurando atualização…");
        new Thread(() -> {
            String latest = null;
            HttpURLConnection c = null;
            try {
                c = (HttpURLConnection) new URL(Net.REPO + "/releases/latest").openConnection();
                c.setRequestMethod("HEAD");
                c.setInstanceFollowRedirects(false);
                c.setConnectTimeout(8000);
                c.setReadTimeout(8000);
                latest = Net.versionFromTag(c.getHeaderField("Location"));
            } catch (Exception ignored) {
                // sem internet: tenta de novo na próxima vez
            } finally {
                if (c != null) c.disconnect();
            }
            final String found = latest;
            ui.post(() -> {
                if (activity.isFinishing() || activity.isDestroyed()) return;
                if (found != null && Net.newer(found, version())) {
                    offer(found);
                } else if (asked) {
                    toast(found == null ? "Não consegui consultar o GitHub. Confira a internet."
                            : "Você já está na versão mais nova.");
                }
            });
        }).start();
    }

    private void offer(String latest) {
        new AlertDialog.Builder(activity)
                .setTitle("Nova versão " + latest)
                .setMessage("Atualizar o Syntra Mobile agora?")
                .setPositiveButton("Atualizar", (d, w) -> install(latest))
                .setNegativeButton("Depois", null)
                .show();
    }

    private void install(String latest) {
        if (!activity.getPackageManager().canRequestPackageInstalls()) {
            waiting = latest;
            new AlertDialog.Builder(activity)
                    .setTitle("Permissão para atualizar")
                    .setMessage("Na próxima tela, permita que o Syntra Mobile instale apps e volte para cá.")
                    .setPositiveButton("Abrir", (d, w) -> activity.startActivity(new Intent(
                            Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                            Uri.parse("package:" + activity.getPackageName()))))
                    .setNegativeButton("Cancelar", (d, w) -> waiting = null)
                    .show();
            return;
        }
        busy = true;
        progress = new AlertDialog.Builder(activity).setTitle("Baixando a versão " + latest)
                .setMessage("0%").setCancelable(false).show();
        new Thread(() -> download(latest)).start();
    }

    private void download(String latest) {
        PackageInstaller installer = activity.getPackageManager().getPackageInstaller();
        int id = -1;
        HttpURLConnection c = null;
        try {
            PackageInstaller.SessionParams params =
                    new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            params.setAppPackageName(activity.getPackageName());
            c = (HttpURLConnection) new URL(Net.apkUrl(latest)).openConnection();
            c.setConnectTimeout(15000);
            c.setReadTimeout(30000);
            if (c.getResponseCode() != 200) throw new java.io.IOException("HTTP " + c.getResponseCode());
            long total = c.getContentLengthLong(), copied = 0;
            id = installer.createSession(params);
            try (PackageInstaller.Session session = installer.openSession(id)) {
                try (InputStream in = c.getInputStream(); OutputStream out = session.openWrite("app.apk", 0, -1)) {
                    byte[] buffer = new byte[64 * 1024];
                    int n, shown = -1;
                    while ((n = in.read(buffer)) > 0) {
                        out.write(buffer, 0, n);
                        copied += n;
                        int percent = total > 0 ? (int) (copied * 100 / total) : 0;
                        if (percent != shown) {
                            shown = percent;
                            ui.post(() -> {
                                if (progress != null) progress.setMessage(percent + "%");
                            });
                        }
                    }
                    session.fsync(out);
                }
                if (total > 0 && copied != total) throw new java.io.IOException("download incompleto");
                Intent answer = new Intent(ACTION).setPackage(activity.getPackageName());
                int flags = PendingIntent.FLAG_UPDATE_CURRENT
                        | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
                session.commit(PendingIntent.getBroadcast(activity, id, answer, flags).getIntentSender());
            }
            ui.post(this::finished);
        } catch (Exception e) {
            if (id >= 0) {
                try {
                    installer.abandonSession(id);
                } catch (Exception ignored) {
                    // já não existe
                }
            }
            ui.post(() -> {
                finished();
                message("Não deu para baixar a atualização. Confira a internet e tente de novo.");
            });
        } finally {
            if (c != null) c.disconnect();
        }
    }

    private void finished() {
        busy = false;
        if (progress != null && !activity.isDestroyed()) progress.dismiss();
        progress = null;
    }

    @SuppressWarnings("deprecation")
    private void installStatus(Intent intent) {
        int code = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        if (code == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            Intent confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT);
            if (confirm != null) activity.startActivity(confirm);
        } else if (code == PackageInstaller.STATUS_FAILURE_CONFLICT
                || code == PackageInstaller.STATUS_FAILURE_INCOMPATIBLE) {
            message("O Android recusou: essa versão foi assinada com outra chave. Desinstale o app e baixe de novo.");
        } else if (code != PackageInstaller.STATUS_SUCCESS && code != PackageInstaller.STATUS_FAILURE_ABORTED) {
            message("Não deu para instalar a atualização.");
        }
    }

    /** Voltou da tela de permissão: continua de onde parou. */
    void resume() {
        if (waiting != null && activity.getPackageManager().canRequestPackageInstalls()) {
            String latest = waiting;
            waiting = null;
            install(latest);
        }
    }

    void destroy() {
        activity.unregisterReceiver(status);
    }

    private void message(String text) {
        if (activity.isFinishing() || activity.isDestroyed()) return;
        new AlertDialog.Builder(activity).setTitle("Syntra Mobile").setMessage(text)
                .setPositiveButton("Ok", null).show();
    }

    private void toast(String text) {
        Toast.makeText(activity, text, Toast.LENGTH_SHORT).show();
    }
}
