#!/bin/sh
# The image build runs this with no network and no mounted live volumes.
set -eu
test "$(id -un)" = frappe
test "$(pwd)" = /home/frappe/frappe-bench
test ! -e apps/otkrytie
test -d assets && test ! -L assets
test ! -e sites/assets && test ! -L sites/assets
test -x env/bin/python
for app in frappe erpnext education hrms; do
  test -d "apps/$app"
done
set -- /opt/otkrytie-input/otkrytie-*-py3-none-any.whl
test "$#" = 1 && test -f "$1"
(cd /opt/otkrytie-input && sha256sum --check SHA256SUMS)
env/bin/python -c 'import sys; assert sys.version_info[:2] == (3, 14), sys.version'
# Use the installed uv and exactly one wheel. No dependency resolver fetch,
# no edit to an upstream app, no Git clone and no Frappe/Yarn asset build.
uv --no-cache pip install --no-index --offline --no-deps --python env/bin/python   --target "$PWD/apps/otkrytie" "$1"
test -f apps/otkrytie/otkrytie/hooks.py
test -s apps/otkrytie/otkrytie/locale/ru.po
test ! -d apps/otkrytie/otkrytie/public
purelib=$(env/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
test ! -e "$purelib/otkrytie-local.pth"
printf '%s\n' "$PWD/apps/otkrytie" > "$purelib/otkrytie-local.pth"
env/bin/python - <<'PY'
from importlib.metadata import version
from pathlib import Path
import otkrytie
assert Path(otkrytie.__file__).resolve() == Path("apps/otkrytie/otkrytie/__init__.py").resolve()
assert version("otkrytie") == otkrytie.__version__
PY
# This is the image's disposable bench seed. Official Compose configurator
# repeats this step on the actual sites volume when the new image is selected.
ls -1 apps > sites/apps.txt
# The official layered runtime moves assets out of the declared sites volume.
# Use its expected layout for compilation, then let its entrypoint recreate
# the link at runtime. The MO survives any container/volume recreation.
ln -s "$PWD/assets" sites/assets
trap 'rm -f sites/assets' EXIT
bench compile-po-to-mo --app otkrytie --locale ru --force
test -s "$PWD/assets/locale/ru/LC_MESSAGES/otkrytie.mo"
