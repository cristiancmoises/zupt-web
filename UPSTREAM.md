# Upstream provenance

## ZUPT 5.2.11 (default image)

The default image builds the Rust CLI from Git commit
`a24aa335ab7ef6d35024a894615a40b8a6c0149c`, the target of the signed
annotated tag [`v5.2.11`](https://github.com/cristiancmoises/zupt/releases/tag/v5.2.11).
Verify the tag before relying on that commit:

```sh
git clone https://github.com/cristiancmoises/zupt.git && cd zupt
git verify-tag v5.2.11
test "$(git rev-parse 'v5.2.11^{commit}')" = a24aa335ab7ef6d35024a894615a40b8a6c0149c
```

The signing key fingerprint is `0CFA43B9AA9642EAAF2BE983C4C661C9ECFB46E8`.
BuildKit fetches the commit; Cargo then builds and tests the CLI offline with
the vendored crates, and the image installs the component license notices.
The built CLI must report `zupt 5.2.11 (Rust)`. Web 5.2.14 packages CLI
5.2.11; the two versions are independent.

## C 5.2.10 (legacy-c-5.2.10 target)

The bundled `zupt-5.2.10/` directory matches the bytes of all 294 regular files in the
[official ZUPT 5.2.10 source package](https://github.com/cristiancmoises/zupt/releases/tag/v5.2.10).
Its executable modes were restored separately from immutable Git commit
`0165fbd78faf78046d49e004622820ef79061f17`; the archive does not preserve them.
Only the `legacy-c-5.2.10` target uses this tree.

ZUPT extracts regular files with mode 0600, including executable payloads.
After verifying a Web source package's signed checksums, restore only its
required entry points as shown in the [English](README.md#run) or
[Português do Brasil](README.pt-BR.md#execução) instructions. Do not add
execute permission recursively.

| Field | Value |
|---|---|
| Repository | `https://github.com/cristiancmoises/zupt` |
| Release | `v5.2.10` |
| Annotated tag object | `2aeb57cd1552dfcc67083b8f3571c810b3acdb38` |
| Runtime source commit | `0165fbd78faf78046d49e004622820ef79061f17` |
| Source asset | `zupt-5.2.10-source.zupt` |
| SHA-256 | `4173038fb8a7cd810d452268c2e32e7c976fbea0c1865efc4a8dcabfd41bbae9` |
| Source asset size | 1292464 bytes |
| Extracted regular files | 294 files, 3744560 bytes |
| Bundled manifest | `zupt-5.2.10.SHA256SUMS` |
| Manifest SHA-256 | `7c93bde2d3c0b07b0f866c48ef057541af540bf0bc5e7484db9bdb0c8d85aaf7` |
| Codec / archive format | VaptVupt 2.65.13 / ZUPT v1.6 |
| Release-signing fingerprint | `0CFA43B9AA9642EAAF2BE983C4C661C9ECFB46E8` |

The manifest uses paths relative to `zupt-5.2.10/`. `build-zupt.sh` checks
every canonical digest and the complete file set before compiling.
`verify-vendor.py` accepts canonical LF or its exact pure CRLF transformation
only for `gui/packaging/windows/build-windows.bat` and
`packaging/portable/zupt-gui.bat`, as declared by upstream `.gitattributes`.
Mixed/bare-CR endings, undeclared transformations, duplicate/traversing paths,
symlinks, and special files are rejected. To verify a clean source tree without building it:

```sh
./build-zupt.sh --verify-only
```

To check a downloaded source package, use an existing compatible ZUPT CLI and
GnuPG. Confirm the signing fingerprint through a trusted channel; a key shipped
beside a package is not sufficient evidence of its identity.

```sh
release_url=https://github.com/cristiancmoises/zupt/releases/download/v5.2.10
curl -fLO "$release_url/zupt-5.2.10-source.zupt"
curl -fLO "$release_url/SHA256SUMS"
curl -fLO "$release_url/SHA256SUMS.asc"
curl -fLO "$release_url/release-key.asc"
verify_keyring=$(mktemp -d)
chmod 0700 "$verify_keyring"
gpg --homedir "$verify_keyring" --import release-key.asc
test "$(gpg --homedir "$verify_keyring" --with-colons --fingerprint |
  awk -F: '$1 == "fpr" { print $10; exit }')" =   0CFA43B9AA9642EAAF2BE983C4C661C9ECFB46E8
gpg --homedir "$verify_keyring" --verify SHA256SUMS.asc SHA256SUMS
sha256sum --check --ignore-missing SHA256SUMS
zupt test zupt-5.2.10-source.zupt
mkdir source-review
zupt extract -o source-review zupt-5.2.10-source.zupt
rm -rf -- "$verify_keyring"
```

Compare the extracted payload with the bundled manifest before replacing any
source. Preserve all `LICENSE*`, `NOTICE`, `THIRD-PARTY-NOTICES.md`, and
per-file notices. Do not fill paths from another upstream revision or change
vendored code to make a downstream gate pass.

The legacy target builds the C11 CLI. The bundled Rust `no_std` varint experiment is
not used by that target. VaptVupt remains the codec/API name in `vaptvupt_api.c`
and the `--vaptvupt` option; it is not the web-project name. External opaque
SDK/PQBOX integrations are disabled with `WITH_SDK=0 WITH_PQBOX=0`.


## Restoring archives from the C 5.2.10 release

Run the default Rust image on port 8181 and the `legacy-c-5.2.10` target on
port 8282 as a separate Compose project. The override keeps the same runtime
user, read-only root and private tmpfs.

```sh
docker compose up --build -d
PORT_HOST=8282 docker compose -p zupt-web-legacy -f docker-compose.yml -f docker-compose.legacy.yml up --build -d
python3 tests/container_http_smoke.py --base-url http://127.0.0.1:8181
python3 tests/live_smoke.py --base-url http://127.0.0.1:8181 --legacy-url http://127.0.0.1:8282
```

New hybrid and full-PQ keys have version 2 and use ML-KEM-1024. To restore
native ML-KEM-768 archives, supply the original version 1 private key in the
matching hybrid or full-PQ field. The cross-version smoke generates synthetic
keys and archives with the C service, verifies them through Rust, and compares
the downloaded contents with the original bytes.
