#!/usr/bin/env bash
# Research branch only: no pushing, binary uploads, or live site access.
set -euo pipefail
umask 077
test "${GITHUB_ACTIONS:-}" = true
test "${GITHUB_REF:-}" = refs/heads/research/wkhtmltox-source-build
root=$(cd "$(dirname "$0")/../.." && pwd)
lab="$root/research/wkhtmltox"
evidence="${RUNNER_TEMP:?}/wkhtml-research-evidence"
work="$RUNNER_TEMP/wkhtml-source-worktree"
pack="$work/packaging"
source="$work/wkhtmltopdf"
target="$pack/targets/bookworm-amd64"
mkdir -p "$evidence" "$work"
locked() { jq -er ".$1" "$lab/lock.json"; }
phase=${1:?phase required}
printf '%s %s\n' "$(date -u +'%FT%TZ')" "$phase" | tee -a "$evidence/timeline.txt"
git_source() {
    local destination=$1 url=$2 revision=$3
    [[ $url == https://github.com/wkhtmltopdf/*.git || $url == https://github.com/frappe/frappe_docker.git ]]
    [[ $revision =~ ^[0-9a-f]{40}$ ]]
    git init -q "$destination"
    git -C "$destination" remote add origin "$url"
    git -C "$destination" fetch --quiet --no-tags --depth 1 origin "$revision"
    git -C "$destination" -c advice.detachedHead=false checkout --quiet --detach FETCH_HEAD
    test "$(git -C "$destination" rev-parse HEAD)" = "$revision"
}
record_objects() {
    (cd "$target/app" && find . -type f -name '*.o' -print0 | sort -z | xargs -r -0 sha256sum) > "$evidence/app-objects-$1.sha256"
    test -s "$evidence/app-objects-$1.sha256"
    sha256sum "$target/qt/lib/libQtGui.a" > "$evidence/qt-gui-$1.sha256"
}
package_pass() {
    local pass=$1 log="$work/vendor-$1.log"
    if ! (cd "$pack" && python ./build package-docker --iteration 3 bookworm-amd64 "$source") > "$log" 2>&1; then
        tail -n 180 "$log" | tee "$evidence/failure-$pass.txt" >&2
        return 1
    fi
    tail -n 20 "$log" | tee "$evidence/build-tail-$pass.txt"
    grep -E -- ' -o [^ ]*(wkhtmltopdf|libwkhtmltox[.]so)[^ ]* ' "$log" | tail -n 40 > "$evidence/link-$pass.txt" || true
    if [[ ! -s "$evidence/link-$pass.txt" ]]; then
        echo "Expected vendor application link commands" >&2; return 1
    fi
    mapfile -t packages < <(find "$pack/targets" -maxdepth 1 -name 'wkhtmltox*.deb')
    test "${#packages[@]}" = 1
    test "$(dpkg-deb -f "${packages[0]}" Version)" = '1:0.12.6.1-3.bookworm'
    local ctx="$work/overlay-$pass"
    mkdir "$ctx"
    cp "${packages[0]}" "$ctx/wkhtmltox.deb"
    sha256sum "$ctx/wkhtmltox.deb" > "$evidence/deb-$pass.sha256"
    dpkg-deb -f "$ctx/wkhtmltox.deb" > "$evidence/deb-$pass.control"
    sha256sum "$target/wkhtmltox/bin/wkhtmltopdf" > "$evidence/native-$pass.sha256"
    readelf -d "$target/wkhtmltox/bin/wkhtmltopdf" > "$evidence/native-$pass.dynamic.txt"
    record_objects "$pass"
}
overlay_image() {
    local pass=$1 base=$2 image=$3 ctx="$work/overlay-$1"
    cat > "$ctx/Dockerfile" <<'DOCKER'
ARG BASE
FROM ${BASE}
USER root
COPY wkhtmltox.deb /tmp/otkrytie-source-rebuilt.deb
RUN dpkg -i /tmp/otkrytie-source-rebuilt.deb && rm /tmp/otkrytie-source-rebuilt.deb
USER frappe
DOCKER
    docker build --platform linux/amd64 --build-arg "BASE=$base" --tag "$image" "$ctx"
    local installed
    installed=$(docker run --rm --network none --entrypoint sha256sum "$image" /usr/local/bin/wkhtmltopdf | cut -d' ' -f1)
    test "$installed" = "$(cut -d' ' -f1 < "$evidence/native-$pass.sha256")"
    docker image inspect --format '{{.Id}}' "$image" > "$evidence/image-$pass.txt"
}
raw_pdf() {
    local pass=$1 base=$2 image="otkrytie-wkhtml-source-research:$1"
    overlay_image "$pass" "$base" "$image"
    local probe="$work/pdf-$pass"
    mkdir "$probe"
    cp "$lab/a4.html" "$probe/"
    docker run --rm --network none --cap-drop ALL --user "$(id -u):$(id -g)"         --mount "type=bind,src=$probe,dst=/probe" --entrypoint /usr/local/bin/wkhtmltopdf         "$image" --version | tee "$evidence/version-$pass.txt"
    grep -Fq 'wkhtmltopdf 0.12.6.1 (with patched qt)' "$evidence/version-$pass.txt"
    docker run --rm --network none --cap-drop ALL --user "$(id -u):$(id -g)"         --mount "type=bind,src=$probe,dst=/probe" --entrypoint /usr/local/bin/wkhtmltopdf         "$image" --quiet --disable-javascript --disable-local-file-access --encoding utf-8 --page-size A4 /probe/a4.html /probe/a4.pdf
    python "$lab/check_pdf.py" "$pass" "$probe/a4.pdf" | tee "$evidence/pdf-$pass.txt"
}
frappe_base=$(jq -er '.images.base' "$root/deploy/stack.lock.json")
case "$phase" in
    preflight)
        test "$(uname -m)" = x86_64
        docker info --format '{{.OSType}} {{.Architecture}} {{.NCPU}} {{.MemTotal}}' | tee "$evidence/docker-host.txt"
        df -h "$RUNNER_TEMP" | tee "$evidence/disk.txt"
        test "$(df -Pk "$RUNNER_TEMP" | awk 'NR==2{print $4}')" -ge 8388608
        ;;
    prepare)
        cp "$lab/lock.json" "$evidence/input-lock.json"
        c=$(nproc)
        if ((c > 3)); then c=3; fi
        git_source "$pack" https://github.com/wkhtmltopdf/packaging.git "$(locked packaging)"
        git_source "$source" https://github.com/wkhtmltopdf/wkhtmltopdf.git "$(locked wkhtmltopdf)"
        test "$(git -C "$source" ls-tree HEAD qt | awk '{print $3}')" = "$(locked qt)"
        git_source "$source/qt" https://github.com/wkhtmltopdf/qt.git "$(locked qt)"
        test "$(cat "$source/VERSION")" = 0.12.6.1
        sha256sum /etc/ssl/certs/ca-certificates.crt > "$evidence/runner-ca.sha256"
        python "$lab/overlay.py" overlay "$lab/lock.json" "$pack" /etc/ssl/certs/ca-certificates.crt "$c"
        git -C "$pack" diff > "$evidence/vendor-overlay.diff"
        cp "$pack"/docker/otkrytie-{snapshot.list,inrelease.sha256,check-snapshot.sh} "$evidence/"
        (cd "$pack" && python ./build list-targets) | grep -F bookworm-amd64
        ;;
    original)
        package_pass original
        docker run --rm --network none --entrypoint cat otkrytie-wkhtml-compiler:bookworm-amd64             /usr/local/share/otkrytie-research/compiler-packages.tsv > "$evidence/compiler-packages.tsv"
        raw_pdf original "$frappe_base"
        ;;
    relink)
        python "$lab/overlay.py" mark "$source/qt"
        git -C "$source/qt" diff > "$evidence/qt-metadata-probe.diff"
        package_pass relinked
        cmp "$evidence/app-objects-original.sha256" "$evidence/app-objects-relinked.sha256"
        if cmp -s "$evidence/qt-gui-original.sha256" "$evidence/qt-gui-relinked.sha256" ||
           cmp -s "$evidence/native-original.sha256" "$evidence/native-relinked.sha256"; then
            echo "The marked Qt archive or linked executable did not change" >&2; exit 1
        fi
        raw_pdf relinked "$frappe_base"
        ;;
    frappe)
        if grep -q OTKRYTIE_QT_SOURCE_RELINK_PROBE_83 "$evidence/pdf-original.txt"; then
            echo "Never use the marked build in the Frappe test" >&2; exit 1
        fi
        test -s "$evidence/pdf-relinked.txt"
        # Artifacts intentionally contain text only. The preserved object trees were used
        # for relink above; remove those temporary trees before building the app stack.
        rm -rf -- "$pack/targets" "$source"
        docker rmi otkrytie-wkhtml-source-research:original otkrytie-wkhtml-source-research:relinked             otkrytie-wkhtml-compiler:bookworm-amd64
        df -h "$RUNNER_TEMP" | tee "$evidence/disk-before-frappe.txt"
        test "$(df -Pk "$RUNNER_TEMP" | awk 'NR==2{print $4}')" -ge 8388608
        upstream=$(jq -er '.frappe_docker' "$root/deploy/stack.lock.json")
        git_source "$work/frappe-docker" https://github.com/frappe/frappe_docker.git "$upstream"
        python -m pip install 'playwright==1.56.0'
        bash "$root/scripts/build_image.sh" "$work/frappe-docker" otkrytie:qt-source-baseline
        overlay_image original otkrytie:qt-source-baseline otkrytie:qt-source-frappe
        PRINT_COMPAT_SMOKE=1 bash "$root/scripts/smoke.sh" "$work/frappe-docker" otkrytie:qt-source-frappe
        ;;
    *) exit 2 ;;
esac
