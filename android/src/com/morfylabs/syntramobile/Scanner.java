package com.morfylabs.syntramobile;

import android.app.Activity;
import android.graphics.Color;
import android.hardware.Camera;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.widget.FrameLayout;
import android.widget.TextView;

import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Predicate;

/** Câmera em tela cheia que procura o QR code do PC. A API antiga de câmera basta e não pede bibliotecas. */
@SuppressWarnings("deprecation")
final class Scanner extends FrameLayout implements SurfaceHolder.Callback, Camera.PreviewCallback {
    private final Activity activity;
    private final Predicate<String> found;  // devolve true quando o código é do Syntra
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService decoder = Executors.newSingleThreadExecutor();
    private final SurfaceView preview;
    private final TextView note;
    private Camera camera;
    private int width, height;
    private boolean ready, done;

    Scanner(Activity activity, Predicate<String> found, Runnable cancel) {
        super(activity);
        this.activity = activity;
        this.found = found;
        setBackgroundColor(Color.BLACK);
        setClickable(true);  // os toques não passam para a tela de trás
        preview = new SurfaceView(activity);
        preview.getHolder().addCallback(this);
        addView(preview, new LayoutParams(-1, -1, Gravity.CENTER));
        note = label("Aponte para o QR code que aparece no Syntra do PC", 15);
        addView(note, new LayoutParams(-1, -2, Gravity.TOP));
        TextView back = label("Cancelar", 17);
        back.setOnClickListener(v -> cancel.run());
        addView(back, new LayoutParams(-1, -2, Gravity.BOTTOM));
    }

    private TextView label(String value, int sp) {
        TextView t = new TextView(activity);
        t.setText(value);
        t.setTextSize(sp);
        t.setTextColor(Color.WHITE);
        t.setGravity(Gravity.CENTER);
        t.setBackgroundColor(0xB00A0B1E);
        int pad = Math.round(16 * getResources().getDisplayMetrics().density);
        t.setPadding(pad, pad, pad, pad);
        return t;
    }

    void start() {
        if (camera != null || !ready || done) return;
        try {
            int id = 0;
            Camera.CameraInfo info = new Camera.CameraInfo();
            for (int i = 0; i < Camera.getNumberOfCameras(); i++) {
                Camera.getCameraInfo(i, info);
                if (info.facing == Camera.CameraInfo.CAMERA_FACING_BACK) {
                    id = i;
                    break;
                }
            }
            camera = Camera.open(id);
            Camera.getCameraInfo(id, info);
            int rotation = activity.getWindowManager().getDefaultDisplay().getRotation();
            int degrees = rotation == Surface.ROTATION_90 ? 90 : rotation == Surface.ROTATION_180 ? 180
                    : rotation == Surface.ROTATION_270 ? 270 : 0;
            int turn = (info.orientation - degrees + 360) % 360;
            camera.setDisplayOrientation(turn);

            Camera.Parameters params = camera.getParameters();
            Camera.Size best = closest(params.getSupportedPreviewSizes(), 1280 * 720);
            params.setPreviewSize(best.width, best.height);
            List<String> focus = params.getSupportedFocusModes();
            if (focus.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE)) {
                params.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
            }
            camera.setParameters(params);
            width = best.width;
            height = best.height;
            keepShape(turn % 180 == 0 ? (float) width / height : (float) height / width);
            camera.setPreviewDisplay(preview.getHolder());
            camera.startPreview();
            camera.setOneShotPreviewCallback(this);
        } catch (Exception e) {
            stop();
            note.setText("Não consegui abrir a câmera. Feche outros apps que a usam e tente de novo.");
        }
    }

    private static Camera.Size closest(List<Camera.Size> sizes, int area) {
        Camera.Size best = sizes.get(0);
        for (Camera.Size s : sizes) {
            if (Math.abs(s.width * s.height - area) < Math.abs(best.width * best.height - area)) best = s;
        }
        return best;
    }

    /** Sem esticar a imagem: a maior área com essa proporção que cabe na tela. */
    private void keepShape(float ratio) {
        int w = getWidth(), h = getHeight();
        if (w == 0 || h == 0) return;
        LayoutParams p = w / ratio <= h ? new LayoutParams(w, Math.round(w / ratio), Gravity.CENTER)
                : new LayoutParams(Math.round(h * ratio), h, Gravity.CENTER);
        preview.setLayoutParams(p);
    }

    void stop() {
        if (camera != null) {
            camera.setOneShotPreviewCallback(null);
            camera.stopPreview();
            camera.release();
            camera = null;
        }
    }

    void close() {
        done = true;
        stop();
        decoder.shutdown();
    }

    @Override
    public void onPreviewFrame(byte[] data, Camera from) {
        if (done || data == null) return;
        final int w = width, h = height;
        decoder.execute(() -> {
            final String text = Qr.decode(data, w, h);
            ui.post(() -> {
                if (done || camera == null) return;
                if (text != null) {
                    if (found.test(text)) return;
                    note.setText("Esse não é o QR code do Syntra. Use o que aparece em Ajustes > Integrações.");
                }
                camera.setOneShotPreviewCallback(this);
            });
        });
    }

    @Override
    public void surfaceCreated(SurfaceHolder holder) {
        ready = true;
        start();
    }

    @Override
    public void surfaceChanged(SurfaceHolder holder, int format, int w, int h) {
    }

    @Override
    public void surfaceDestroyed(SurfaceHolder holder) {
        ready = false;
        stop();
    }
}
