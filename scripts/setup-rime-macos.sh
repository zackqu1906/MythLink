#!/bin/bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME="$PROJECT_ROOT/.runtime"
RIME_ROOT="$RUNTIME/rime"
if [[ "$(uname -s)" != Darwin ]]; then
    echo 'Rime input method setup requires macOS.' >&2
    exit 1
fi
if [[ -f "$RIME_ROOT/shared/build/double_pinyin_flypy.schema.yaml" ]]; then
    echo "Rime is ready at $RIME_ROOT"
    exit 0
fi
mkdir -p "$RUNTIME"
LOCK="$RUNTIME/rime.setup.lock"
mkdir "$LOCK"
trap 'rmdir "$LOCK"' EXIT
TEMP="$(mktemp -d "$RUNTIME/rime-setup.XXXXXX")"
trap 'rm -rf "$TEMP"; rmdir "$LOCK"' EXIT
if [[ -e "$RIME_ROOT" ]]; then
    echo "The existing Rime setup is incomplete: $RIME_ROOT" >&2
    exit 1
fi

download() {
    local url="$1" destination="$2" digest="$3"
    curl --fail --location --silent --show-error --retry 2 --max-time 120 "$url" -o "$destination"
    printf '%s  %s\n' "$digest" "$destination" | shasum -a 256 -c --status
}

echo 'Downloading the pinned Rime runtime and schemas…'
# Squirrel 0.18 supplies a universal librime 1.11.2 with its dependencies linked in.
download https://github.com/rime/squirrel/releases/download/0.18/Squirrel-0.18.zip "$TEMP/squirrel.zip" \
    467e23babbd1b0c74887a45b299e750aa4398f069f77345b00f436b68c310a3a
unzip -q "$TEMP/squirrel.zip" -d "$TEMP"
pkgutil --expand-full "$TEMP/Squirrel.pkg" "$TEMP/squirrel"
SQUIRREL="$TEMP/squirrel/Payload/Squirrel.app/Contents"

PAYLOAD="$TEMP/rime"
SHARED="$PAYLOAD/shared"
mkdir -p "$PAYLOAD/include" "$PAYLOAD/lib" "$SHARED/licenses" "$TEMP/user"
download https://raw.githubusercontent.com/rime/librime/1.11.2/src/rime_api.h "$PAYLOAD/include/rime_api.h" \
    95dc32510ace15e49b8f50c4cd852cd9888a80506833bde77191edda851244ce
download https://raw.githubusercontent.com/rime/librime/1.11.2/LICENSE "$SHARED/licenses/librime.txt" \
    f67d27a6d2d586fcfed4b4c886a83747095396a39b6641e18e855086be2ec400
cp "$SQUIRREL/Frameworks/librime.1.dylib" "$PAYLOAD/lib/"
cp "$SQUIRREL/Resources/LICENSE.txt" "$SHARED/licenses/squirrel.txt"
BASE="$SQUIRREL/SharedSupport"
cp "$BASE"/{essay.txt,key_bindings.yaml,luna_pinyin.dict.yaml,luna_pinyin.schema.yaml,luna_pinyin_simp.schema.yaml,pinyin.yaml,punctuation.yaml,stroke.dict.yaml,stroke.schema.yaml,symbols.yaml} "$SHARED/"
cp -R "$BASE/opencc" "$SHARED/"
awk '
    /^schema_list:$/ {
        print "schema_list:\n  - schema: luna_pinyin_simp\n  - schema: wubi86\n  - schema: double_pinyin_flypy"
        in_schema_list = 1
        next
    }
    in_schema_list && /^  - schema:/ { next }
    { in_schema_list = 0; print }
' "$BASE/default.yaml" > "$SHARED/default.yaml"

add_schema() {
    local name="$1" revision="$2" digest="$3"
    shift 3
    download "https://codeload.github.com/rime/rime-$name/tar.gz/$revision" "$TEMP/$name.tgz" "$digest"
    mkdir "$TEMP/$name"
    tar -xzf "$TEMP/$name.tgz" --strip-components 1 -C "$TEMP/$name"
    for file in "$@"; do
        cp "$TEMP/$name/$file" "$SHARED/"
    done
    cp "$TEMP/$name/LICENSE" "$SHARED/licenses/$name.txt"
}
add_schema wubi 152a0d3f3efe40cae216d1e3b338242446848d07 \
    4353c2a1dc581e7794cd1e7c8c8628edda565790e2b8b4163c0cdc96ba8c8642 wubi86.schema.yaml wubi86.dict.yaml
add_schema pinyin-simp 0c6861ef7420ee780270ca6d993d18d4101049d0 \
    46f37114a7929ecc01003a236803c8b1e5198382e6a21f83fae036604a6b08bf pinyin_simp.schema.yaml pinyin_simp.dict.yaml
add_schema double-pinyin 01a13287cbd27819be1c34fa1ddc1b3643d5001b \
    606fcc81195a04be52f15746dc4652454156e75e17417008772670859e31b208 double_pinyin_flypy.schema.yaml

# Keep Flypy's default output consistent with the other two schemas.
cat > "$SHARED/double_pinyin_flypy.custom.yaml" <<'YAML'
patch:
  switches/@2/reset: 1
YAML

GLOG_minloglevel=1 "$SQUIRREL/MacOS/rime_deployer" --build "$TEMP/user" "$SHARED" "$SHARED/build"
for schema in luna_pinyin_simp wubi86 double_pinyin_flypy; do
    if [[ ! -s "$SHARED/build/$schema.prism.bin" ]]; then
        echo "Rime did not build the $schema schema." >&2
        exit 1
    fi
done
mv "$PAYLOAD" "$RIME_ROOT"
echo "Rime is ready at $RIME_ROOT"
