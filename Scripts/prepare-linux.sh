#!/usr/bin/env bash
# Codex Cloud, Debian 13 x86_64. Does not install Xcode or any device tooling.
set -euo pipefail
. /etc/os-release
if [[ "$ID" != debian || "$VERSION_ID" != 13 || $(uname -m) != x86_64 ]]; then
    echo 'Use Swift 6.2+, libssl-dev, libsqlite3-dev and zlib1g-dev for your Linux distribution.' >&2
    exit 1
fi
for header in openssl/sha.h zlib.h; do
    test -e "/usr/include/$header" || { echo "Missing $header" >&2; exit 1; }
done
prefix="$HOME/.local"
mkdir -p "$prefix/bin" "$prefix/lib" "$prefix/include"
work=$(mktemp -d "$prefix/.papers-setup-XXXXXXXX")
trap 'rm -rf "$work"' EXIT
fetch() {
    curl --fail --silent --show-error --location --retry 3 --proto '=https' --proto-redir '=https' "$1" -o "$work/$2"
    printf '%s  %s\n' "$3" "$work/$2" | sha256sum --check --status
}
export PATH="$prefix/bin:$PATH"
if ! command -v swift >/dev/null; then
    # SHA-256 of the swift.org-signed release, verified before pinning.
    toolchain="$prefix/swift-6.4.4"
    if [[ ! -x "$toolchain/usr/bin/swift" ]]; then
        test ! -e "$toolchain"
        fetch 'https://download.swift.org/swift-6.4.4-release/debian13/swift-6.4.4-RELEASE/swift-6.4.4-RELEASE-debian13.tar.gz' swift.tar.gz \
          201f8c92f8e44b1553d0491f6a4eb411f92266c2ff6d875c6293342fdda9e767
        mkdir "$work/swift"
        tar -xzf "$work/swift.tar.gz" -C "$work/swift" --strip-components=1
        test -x "$work/swift/usr/bin/swift"
        mv "$work/swift" "$toolchain"
    fi
    for name in swift swiftc swift-format; do
        if [[ ! -e "$prefix/bin/$name" ]]; then ln -s "$toolchain/usr/bin/$name" "$prefix/bin/$name"; fi
    done
fi
if [[ ! -e /usr/include/sqlite3.h && ! -e "$prefix/include/sqlite3.h" ]]; then
    fetch 'https://deb.debian.org/debian/pool/main/s/sqlite3/libsqlite3-dev_3.46.1-7+deb13u2_amd64.deb' sqlite.deb \
      56e1945d52292b506c1f0bcb77543fea289ccee857c478dcddded40226e1594d
    dpkg-deb --extract "$work/sqlite.deb" "$work/sqlite"
    install -m 644 "$work/sqlite/usr/include/sqlite3.h" "$prefix/include/"
fi
if [[ ! -e /usr/lib/x86_64-linux-gnu/libsqlite3.so && ! -e "$prefix/lib/libsqlite3.so" ]]; then
    test -e /usr/lib/x86_64-linux-gnu/libsqlite3.so.0
    ln -s /usr/lib/x86_64-linux-gnu/libsqlite3.so.0 "$prefix/lib/libsqlite3.so"
fi
cd "$(dirname "$0")/.."
swift --version
swift package dump-package >/dev/null
printf '%s\n' '#include "Platform.h"' 'int main(void) { return !(sqlite3_libversion() && zlibVersion() && SHA256(NULL, 0, NULL)); }' |
    cc -ISources/CPlatform -I"$prefix/include" -x c - -L"$prefix/lib" -lsqlite3 -lz -lcrypto -o "$work/check"
"$work/check"
echo 'Use PATH="$HOME/.local/bin:$PATH" in shells where the user bin directory is absent.'
