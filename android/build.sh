#!/usr/bin/env bash
# Monta o APK do Syntra Mobile só com as ferramentas do Android SDK, sem Gradle. A única biblioteca é a ZXing
# (Apache 2.0, leitura de QR code), baixada do Maven Central e conferida pelo SHA-256.
# Uso: android/build.sh <versão, ex. 0.9.30> <arquivo.apk>
# Assinatura: ANDROID_KEYSTORE_B64 é o arquivo de chaves em base64 (senha e nome padrão "syntramobile" e "syntra",
# ou ANDROID_KEYSTORE_PASSWORD e ANDROID_KEY_ALIAS). Sem ela, uma chave descartável: o app não consegue instalar a
# versão seguinte por cima.
set -euo pipefail

VERSION=$1
OUT=$(realpath -m "$2")
HERE=$(cd "$(dirname "$0")" && pwd)
SDK=${ANDROID_HOME:?defina ANDROID_HOME}
TOOLS=$(ls -d "$SDK"/build-tools/* | sort -V | tail -1)
JAR="$SDK/platforms/android-35/android.jar"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

# 0.9.30 -> 93000: o Android exige um número que só cresce
IFS=. read -r a b c d _ <<< "${VERSION%%.dev*}"
CODE=$(( ${a:-0} * 1000000 + ${b:-0} * 10000 + ${c:-0} * 100 + ${d:-0} ))

cp -r "$HERE/res" "$WORK/res"
mkdir -p "$WORK/res/drawable-nodpi" "$WORK/classes" "$WORK/dex"
cp "$HERE/../syntra_studio/assets/icon.png" "$WORK/res/drawable-nodpi/logo.png"  # logo da tela de conexão

ZXING="$WORK/zxing-core.jar"
curl -fsSL --retry 3 -o "$ZXING" https://repo1.maven.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar
echo "8d8064c1636fdaef7189dd9055c7d59950a8940a12f2293956446ec3c109fd82  $ZXING" | sha256sum -c --quiet

"$TOOLS/aapt2" compile --dir "$WORK/res" -o "$WORK/res.zip"
"$TOOLS/aapt2" link -o "$WORK/base.apk" -I "$JAR" --manifest "$HERE/AndroidManifest.xml" \
  --min-sdk-version 26 --target-sdk-version 35 --version-code "$CODE" --version-name "$VERSION" "$WORK/res.zip"
javac -encoding utf-8 --release 8 -Xlint:-options -classpath "$JAR:$ZXING" -d "$WORK/classes" \
  $(find "$HERE/src" -name '*.java')
"$TOOLS/d8" --lib "$JAR" --min-api 26 --output "$WORK/dex" $(find "$WORK/classes" -name '*.class') "$ZXING"
(cd "$WORK/dex" && zip -q "$WORK/base.apk" classes.dex)
"$TOOLS/zipalign" -f 4 "$WORK/base.apk" "$WORK/aligned.apk"

if [ -n "${ANDROID_KEYSTORE_B64:-}" ]; then
  echo "$ANDROID_KEYSTORE_B64" | tr -d ' \r\n' | base64 -d > "$WORK/key.jks"
  ALIAS=${ANDROID_KEY_ALIAS:-syntra}
  export KS_PASS=${ANDROID_KEYSTORE_PASSWORD:-syntramobile}
else
  echo "::warning::sem ANDROID_KEYSTORE_B64: chave descartável, o app não vai se atualizar por cima"
  ALIAS=syntra
  export KS_PASS=$(head -c 24 /dev/urandom | base64 | tr -d '/+=')
  keytool -genkeypair -keystore "$WORK/key.jks" -alias "$ALIAS" -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=Syntra Mobile" -storepass:env KS_PASS -keypass:env KS_PASS 2>/dev/null
fi
mkdir -p "$(dirname "$OUT")"
"$TOOLS/apksigner" sign --ks "$WORK/key.jks" --ks-key-alias "$ALIAS" --ks-pass env:KS_PASS --key-pass env:KS_PASS \
  --out "$OUT" "$WORK/aligned.apk"
# a impressão digital é pública: serve para conferir que toda versão saiu com a mesma chave
"$TOOLS/apksigner" verify --print-certs "$OUT" | sed -n 's/.*certificate SHA-256 digest: /Certificado SHA-256: /p'
rm -f "$OUT.idsig"
echo "APK $VERSION (código $CODE): $OUT"
