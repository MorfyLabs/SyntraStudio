#!/usr/bin/env bash
# Monta o APK do Syntra Mobile só com as ferramentas do Android SDK (sem Gradle nem bibliotecas).
# Uso: android/build.sh <versão, ex. 0.9.30> <arquivo.apk>
# Assinatura: com ANDROID_KEYSTORE_B64, ANDROID_KEYSTORE_PASSWORD e ANDROID_KEY_ALIAS usa essa chave; sem elas,
# uma chave descartável (para instalar uma versão nova por cima é preciso desinstalar a anterior).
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
mkdir -p "$WORK/res/mipmap-xxxhdpi" "$WORK/classes" "$WORK/dex"
cp "$HERE/../syntra_studio/assets/icon.png" "$WORK/res/mipmap-xxxhdpi/icon.png"

"$TOOLS/aapt2" compile --dir "$WORK/res" -o "$WORK/res.zip"
"$TOOLS/aapt2" link -o "$WORK/base.apk" -I "$JAR" --manifest "$HERE/AndroidManifest.xml" \
  --min-sdk-version 26 --target-sdk-version 35 --version-code "$CODE" --version-name "$VERSION" "$WORK/res.zip"
javac -encoding utf-8 --release 8 -Xlint:-options -classpath "$JAR" -d "$WORK/classes" \
  $(find "$HERE/src" -name '*.java')
"$TOOLS/d8" --lib "$JAR" --min-api 26 --output "$WORK/dex" $(find "$WORK/classes" -name '*.class')
(cd "$WORK/dex" && zip -q "$WORK/base.apk" classes.dex)
"$TOOLS/zipalign" -f 4 "$WORK/base.apk" "$WORK/aligned.apk"

if [ -n "${ANDROID_KEYSTORE_B64:-}" ]; then
  echo "$ANDROID_KEYSTORE_B64" | base64 -d > "$WORK/key.jks"
  ALIAS=$ANDROID_KEY_ALIAS
  export KS_PASS=$ANDROID_KEYSTORE_PASSWORD
else
  ALIAS=syntra
  export KS_PASS=$(head -c 24 /dev/urandom | base64 | tr -d '/+=')
  keytool -genkeypair -keystore "$WORK/key.jks" -alias "$ALIAS" -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=Syntra Mobile" -storepass:env KS_PASS -keypass:env KS_PASS 2>/dev/null
fi
mkdir -p "$(dirname "$OUT")"
"$TOOLS/apksigner" sign --ks "$WORK/key.jks" --ks-key-alias "$ALIAS" --ks-pass env:KS_PASS --key-pass env:KS_PASS \
  --out "$OUT" "$WORK/aligned.apk"
"$TOOLS/apksigner" verify "$OUT"
rm -f "$OUT.idsig"
echo "APK $VERSION (código $CODE): $OUT"
