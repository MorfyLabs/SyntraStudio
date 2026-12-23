package com.morfylabs.syntramobile;

import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Regras de endereço, QR code e versão. Nada de Android aqui, para dar para testar no computador. */
final class Net {
    static final int PORT = 37900;
    static final String REPO = "https://github.com/MorfyLabs/SyntraStudio";
    private static final Pattern ADDRESS = Pattern.compile("^([A-Za-z0-9.-]+?)(?::(\\d{1,5}))?$");
    private static final Pattern QR = Pattern.compile("^http://([A-Za-z0-9.-]+(?::\\d{1,5})?)/?(?:#pin=(\\d{6}))?$");
    private static final Pattern TAG = Pattern.compile("/releases/tag/v(\\d+(?:\\.\\d+){1,3})$");

    private Net() {
    }

    /** "192.168.0.10" ou "nome.local:porta" -> "host:porta"; null se não for um endereço da rede local. */
    static String normalize(String typed) {
        if (typed == null) return null;
        String s = typed.trim();
        if (s.startsWith("http://")) s = s.substring(7);
        int slash = s.indexOf('/');
        if (slash >= 0) s = s.substring(0, slash);
        Matcher m = ADDRESS.matcher(s);
        if (!m.matches() || !isLocal(m.group(1))) return null;
        int port = m.group(2) == null ? PORT : Integer.parseInt(m.group(2));
        return port > 0 && port < 65536 ? m.group(1) + ":" + port : null;
    }

    /** Só rede local: o PIN não pode ir parar na internet por um endereço errado. */
    static boolean isLocal(String host) {
        if (host.matches("\\d{1,3}(\\.\\d{1,3}){3}")) {
            String[] p = host.split("\\.");
            int a = Integer.parseInt(p[0]), b = Integer.parseInt(p[1]);
            return a == 10 || (a == 172 && b >= 16 && b <= 31) || (a == 192 && b == 168) || (a == 169 && b == 254);
        }
        return host.endsWith(".local") || !host.contains(".");
    }

    /** O texto do QR code do PC -> {"host:porta", PIN ou ""}; null se o código não for do Syntra. */
    static String[] parseQr(String text) {
        Matcher m = QR.matcher(text == null ? "" : text.trim());
        if (!m.matches()) return null;
        String host = normalize(m.group(1));
        return host == null ? null : new String[]{host, m.group(2) == null ? "" : m.group(2)};
    }

    /** Endereço para onde o GitHub manda "releases/latest" -> "0.9.31"; null se não for de uma versão. */
    static String versionFromTag(String location) {
        if (location == null) return null;
        Matcher m = TAG.matcher(location);
        return m.find() ? m.group(1) : null;
    }

    static boolean newer(String latest, String current) {
        int[] a = numbers(latest), b = numbers(current);
        for (int i = 0; i < a.length; i++) {
            if (a[i] != b[i]) return a[i] > b[i];
        }
        return false;
    }

    private static int[] numbers(String version) {
        int[] out = new int[4];
        String[] parts = (version == null ? "" : version).split("\\.");
        for (int i = 0; i < out.length && i < parts.length && parts[i].matches("\\d{1,6}"); i++) {
            out[i] = Integer.parseInt(parts[i]);
        }
        return out;
    }

    static String apkUrl(String version) {
        return REPO + "/releases/download/v" + version + "/SyntraMobile-" + version + ".apk";
    }
}
