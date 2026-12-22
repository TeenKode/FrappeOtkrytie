# PlutoPrint source-build candidate: preserve the third native renderer

**Status: source inputs and a two-engine fixture verified, but no substitute wheel/image was built or approved.** This is separate from the legacy patched Qt gate. Do not use it to approve a release.

## Why PlutoPrint cannot silently disappear

Pinned Frappe [pyproject.toml](https://github.com/frappe/frappe/blob/ecba56a120e6b251d74146d4f7727887222973db/pyproject.toml) requires PlutoPrint ~=0.23.0 on Linux/amd64. The pinned [Print Settings](https://github.com/frappe/frappe/blob/ecba56a120e6b251d74146d4f7727887222973db/frappe/printing/doctype/print_settings/print_settings.json) lists wkhtmltopdf, Chrome and PlutoPrint. Its [renderer hook](https://github.com/frappe/frappe/blob/ecba56a120e6b251d74146d4f7727887222973db/frappe/utils/pdf.py#L223-L232) silently falls back to Chrome when the package is missing, page ranges are specified, or [HTML includes blockers](https://github.com/frappe/frappe/blob/ecba56a120e6b251d74146d4f7727887222973db/frappe/utils/pdf_generator/pluto.py#L65-L71) such as CSS grid, scripts or a barcode. Successful PDF output alone is not proof of PlutoPrint.

The [upstream 0.20.0 PlutoBook LICENSE](https://github.com/plutoprint/plutobook/blob/8df624e11bd55d8e4f276ebf559335aa29fb926c/LICENSE) and [source header](https://github.com/plutoprint/plutobook/blob/8df624e11bd55d8e4f276ebf559335aa29fb926c/source/cssparser.cpp) say MPL-2.0. The same git revision's [Meson project declaration](https://github.com/plutoprint/plutobook/blob/8df624e11bd55d8e4f276ebf559335aa29fb926c/meson.build) still says MIT. The wrapper's MIT declaration is not a basis for attributing MIT to the native renderer. Preserve verified upstream texts; resolve discrepancies rather than copying metadata.

## Verified fallback discriminator

Run the same simple A4 HTML in both engines. Do not add `display:grid` here; the Frappe eligibility guard scans the source and would force the Chrome fallback the test is meant to detect.

```html
<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>PlutoPrint synthetic</title>
<style>
@page {size:A4; margin:15mm}
body{font-family:DejaVu Sans,sans-serif}
.chrome{display:none}
@supports (position: sticky) { .pluto{display:none} .chrome{display:block} }
</style></head>
<body>
<p>Синтетический представитель</p>
<p class="pluto">PDFPLUTOCANDIDATE83</p>
<p class="chrome">PDFCHROMEFALLBACK83</p>
</body></html>
```

- **PlutoPrint 0.23.0**, official SHA-checked CPython 3.12 wheel: one A4 PDF, Cyrillic intact, contained only `PDFPLUTOCANDIDATE83`, producer `cairo 1.18.4`.
- **Chrome for Testing 159.0.8154.112**, Linux headless shell: one A4 PDF, Cyrillic intact, contained only `PDFCHROMEFALLBACK83`, producer `Skia/PDF m159`.
- All 32 `plutoprint.libs/` native members in the tested CPython 3.12 and the exact CI-candidate CPython 3.14 wheel matched by entry and SHA-256. In both, `libplutobook-ce7b5c3b.so.0.20.0` is `bb777c432e5e893d32acee7ea6534c83d527aa2e539ca43205045b9efe803649`. The Python extension differs by ABI. This check directly exercised the vendor engines, not Frappe or a new binary.
- Next add this fixture to the disposable native Compose smoke. Request `pdf_generator=PlutoPrint` using the stock Frappe endpoint, and explicit Chrome as its control. Assert Cyrillic, A4, exactly one correct marker each, and keep an independent producer assertion when the fixture has no header/footer (stock PDFTransformer returns the raw body in that case). If either engine changes or produces unexpected output, fail rather than treating a fallback as a pass. Do not persist print defaults on a working site.

## Scope-limited build experiment

1. In a separate disposable amd64 job, use the pinned image's Debian release and exact apt source snapshot. Record development and runtime package identities, source packages, build-tool digests and complete notices. Do **not** pull the vendor Dockerfile's floating clone/RPM dependencies for this experiment.
2. Build and stage [exact PlutoBook source v0.20.0](https://github.com/plutoprint/plutobook/tree/8df624e11bd55d8e4f276ebf559335aa29fb926c). Reuse the upstream system-library build style: `meson setup build --buildtype=release --prefix=/usr/local --wrap-mode=nofallback -Ddefault_library=shared`, `meson compile -C build`, and stage `meson install -C build`. Cairo, Expat, ICU, FreeType, fontconfig, HarfBuzz, curl, libturbojpeg and libwebp are tested upstream dependencies; pin resolved Debian packages and let a missing or unsuitable dep fail. `nofallback` is intentional. If system dependencies cannot provide compatibility and a pinned wrap is needed, hold and review its source, patch, linking and licensing consequences. [Physical pinned wrapper sources and patches](plutobook-0.20.0-wrap-receipts.json) are already verified for that alternative, not approved for automatic fallback.
3. Build the exact PlutoPrint 0.23.0 sdist for image CPython using its official meson-python build and the staged library/pkg-config. The source provides `plutobook-libdir` and `plutobook-incdir` if the normal prefix is not used. Do not repackage a manylinux wheel with opaque libraries; verify runtime dynamically resolves the intended packaged libraries, record ELF NEEDED and loader output, provide the exact replacement source and notices, and match the verify-stage to the eventual exact deployment artifact.
4. In the same isolated image, run stock three-engine PDF tests plus clean installation/adoption/restore. Review legitimate replacement/relinking and license obligations for the exact native files and adjacent dependencies. The pinned source build changes wheel bytes and requires new evidence; it cannot retroactively clear the old vendor wheels. Do not overwrite a live app or change production print settings.

Source receipts: [wheel inputs](NATIVE_WHEEL_SOURCE_RECEIPTS.md) and [legacy Qt experiment](WKHTMLTOX_RELINK_EXPERIMENT.md).
