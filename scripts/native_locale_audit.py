"""Measure static RU coverage of the pinned stock app sources without a site or a database."""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
import csv
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
from typing import Iterable

from babel.messages.jslexer import tokenize
from babel.messages.pofile import read_po

ROOT = Path(__file__).resolve().parents[1]
APPS = ("frappe", "erpnext", "education", "hrms")
LAYER_ORDER = (*APPS, "otkrytie")
EXCLUDE_DIRS = {"tests", "node_modules", "dist", "vendor", "patches", "migrations", "build",
                "locale", "translations", "coverage", "__pycache__", "cypress"}
CODED_SELECT = {"naming_series", "number_format", "float_precision", "currency_precision",
                "minimum_password_score", "icon", "blood_group"}
PLACEHOLDER = re.compile(r"(?<!\{)\{(?:\d+|[\w.\[\]]+)?(?:![rsa])?(?::[^{}]+)?\}(?!\})|(?<!%)%(?:\([\w.]+\))?[#0 +\d.]*[sdif](?![\w%])", re.ASCII)
LATIN = re.compile(r"[A-Za-z]")
CYRILLIC = re.compile(r"[А-Яа-яЁё]")
HTML_SYNTAX = re.compile(r"(?:\{[{%#]|<%|\$\{)")
TECHNICAL_VALUE = re.compile(r"(?:[+\-]?\d+(?:\.\d+)?|#[0-9a-fA-F]{3,8}|(?:https?://|fa fa-|eval:).*)")
STRUCTURES = {
    "doctype": "form", "workspace": "navigation", "workspace_sidebar": "navigation",
    "sidebar": "navigation", "desktop_icon": "navigation", "web_form": "portal_form",
    "report": "report", "print_format": "print_template", "dashboard_chart": "navigation",
    "number_card": "navigation", "module_onboarding": "navigation",
    "onboarding_step": "navigation", "list_filter": "navigation", "kanban_board": "form",
}
FORM_KINDS = {"form", "navigation", "report", "portal_form"}
REVIEWED_NON_PROSE = {"standard_timezone_id", "account_chart_id", "raw_ratio_id", "neutral_product_name"}
ACCOUNT_CHART_PATH = re.compile(
    r"erpnext/accounts/doctype/account/chart_of_accounts/(?:verified|unverified)/[^/]+[.]json"
)
FRAPPE_PRODUCT_NAMES = {
    ("frappe/core/doctype/system_settings/system_settings.json", "fields/dashboards/option", "Insights"),
    ("frappe/core/doctype/system_settings/system_settings.json", "fields/frappectl_section/label", "frappectl"),
    ("frappe/printing/doctype/print_format/print_format.json", "fields/pdf_generator/option", "PlutoPrint"),
    ("frappe/printing/doctype/print_format/print_format.json", "fields/pdf_generator/option", "Typst"),
    ("frappe/printing/doctype/print_settings/print_settings.json", "fields/pdf_generator/option", "PlutoPrint"),
}
MESSAGE_CALLS = {"msgprint", "throw", "alert", "show_alert", "show_error",
                 "set_intro", "show_progress", "frappe.msgprint", "frappe.throw",
                 "frappe.show_alert", "frappe.show_progress", "frappe.show_error"}
PY_GETTEXT = {"_", "_lt", "frappe._", "frappe._lt", "N_", "frappe.N_", "gettext", "pgettext"}
HTML_VISUAL = {"a", "button", "label", "legend", "summary", "option", "title", "h1", "h2", "h3", "h4",
               "h5", "h6", "th", "caption"}
HTML_INERT = {"script", "style", "noscript"}
JINJA_LITERAL = re.compile(r"""(?<![\w.])(?:_|gettext)\(\s*('(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")\s*\)""")


@dataclass(frozen=True)
class Source:
    app: str
    module: str
    surface: str
    path: str
    reference: str
    text: str
    context: str = ""
    disposition: str = "visible_metadata"
    normalize: bool = False


@dataclass(frozen=True)
class Translation:
    app: str
    kind: str
    text: str


class Catalogue:
    def __init__(self):
        self.layers = defaultdict(list)
        self.key_shapes = defaultdict(set)
        self.counts = {}
        self.by_source = defaultdict(set)

    def add(self, source, context, value, app, kind):
        key = flat(source, context)
        self.layers[key].append(Translation(app, kind, value))
        self.key_shapes[key].add((source, context))
        self.by_source[source].add(context)

    def load(self, app, directory, direct_po=None):
        counts = self.counts.setdefault(app, {"pot_keys": None, "po_keys": None, "po_populated": 0,
                                              "po_fuzzy": 0, "po_plural_not_modeled": 0, "csv_keys": None})
        if not direct_po:
            pot = directory / "locale" / "main.pot"
            if pot.is_file():
                counts["pot_keys"] = sum(bool(message.id) for message in read_catalog(pot))
            catalog_csv = directory / "translations" / "ru.csv"
            if catalog_csv.is_file():
                counts["csv_keys"] = 0
                with catalog_csv.open(encoding="utf-8-sig", newline="") as f:
                    for row in csv.reader(f):
                        if len(row) not in (2, 3):
                            if any(row):
                                raise ValueError(f"Invalid upstream translation row in {catalog_csv}")
                            continue
                        counts["csv_keys"] += 1
                        context = row[2] if len(row) == 3 else ""
                        self.add(row[0].replace("\\n", "\n"), context,
                                 row[1].replace("\\n", "\n").strip(), app, "csv")
        po = direct_po or directory / "locale" / "ru.po"
        if po.is_file():
            counts["po_sha256"] = sha256(po.read_bytes()).hexdigest()
            counts["po_keys"] = 0
            for msg in read_catalog(po):
                if not msg.id:
                    continue
                counts["po_keys"] += 1
                if msg.fuzzy:
                    counts["po_fuzzy"] += 1
                elif msg.pluralizable:
                    counts["po_plural_not_modeled"] += 1
                elif msg.string:
                    counts["po_populated"] += 1
                    self.add(msg.id, msg.context or "", msg.string, app, "mo")

    def resolve(self, source: Source):
        keytext = source.text.strip() if source.normalize else source.text
        contextual = self.layers.get(flat(keytext, source.context)) if source.context else None
        # Frappe tests truthiness *after* per-key layer merge: empty CSV can mask
        # an earlier translation, then a contextual miss falls back to plain.
        hits = contextual if contextual and contextual[-1].text else self.layers.get(keytext, [])
        hit = hits[-1] if hits and hits[-1].text else None
        flags = []
        if len({v.text for v in hits if v.text}) > 1:
            flags.append("catalog_disagreement")
        if contextual and contextual[-1].text and hits is contextual:
            flags.append("exact_context")
        elif source.context:
            flags.append("plain_fallback" if hit else "context_missing")
        variants = self.by_source.get(keytext, set())
        if len(variants - {""}) > 1:
            flags.append("multiple_catalog_contexts")
        if len(self.key_shapes.get(flat(keytext, source.context), ())) > 1:
            flags.append("flat_key_collision")
        if source.disposition in {"internal_id", "observability", "source_data", "conditional_hidden"} | REVIEWED_NON_PROSE:
            status = "excluded"
        elif source.disposition in {"dynamic", "unwrapped_candidate"}:
            status = source.disposition
        elif not LATIN.search(keytext) and CYRILLIC.search(keytext):
            status = "native_ru"
        elif not hit:
            status = "missing"
        elif Counter(PLACEHOLDER.findall(keytext)) != Counter(PLACEHOLDER.findall(hit.text)):
            status = "placeholder_mismatch"
        elif LATIN.search(keytext) and not CYRILLIC.search(hit.text):
            # Common neutral acronyms and trademarks remain candidates for review,
            # not an instruction to translate or mass replace them.
            status = "no_cyrillic_review"
        elif hit.app == "otkrytie":
            status = "app_local"
        else:
            status = "same_app" if hit.app == source.app else "inherited"
        return status, hit, flags


def flat(source, context):
    return f"{source}:{context}" if context else source


def read_catalog(path):
    with path.open("rb") as f:
        return read_po(f, abort_invalid=True)


def json_file(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def function_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{function_name(node.value)}.{node.attr}"
    return ""


def literal(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def nodes_with_parents(tree):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def classify_python(call, parents):
    ancestor = parents.get(call)
    while ancestor and not isinstance(ancestor, (ast.stmt, ast.Lambda)):
        if isinstance(ancestor, ast.Call):
            fn = function_name(ancestor.func)
            if fn in MESSAGE_CALLS:
                return "validation", "code_candidate"
            if fn in {"frappe.log_error", "logging.error", "logging.warning", "logging.info"} or re.search(
                r"(?:logger|logging)\.(error|warning|info|debug|exception)$", fn
            ):
                return "diagnostic", "observability"
        ancestor = parents.get(ancestor)
    return "code_python", "code_candidate"


def read_python(path, add, issues):
    try:
        tree = ast.parse(path.read_bytes(), filename=str(path))
    except (SyntaxError, UnicodeError) as error:
        issues[type(error).__name__] += 1
        return
    parents = nodes_with_parents(tree)
    if path.name == "hooks.py":
        # Equivalent static subset of the native navbar extractor, without importing or
        # executing hooks. Only literal standard hook-list label dictionaries are read.
        for statement in tree.body:
            if not isinstance(statement, ast.Assign) or not any(
                getattr(x, "id", "") in {"standard_navbar_items", "standard_help_items"}
                for x in statement.targets
            ):
                continue
            for item in ast.walk(statement.value):
                if isinstance(item, ast.Dict):
                    for key, value in zip(item.keys, item.values, strict=True):
                        if literal(key) == "item_label":
                            add("navigation", f"line:{value.lineno}", literal(value), "",
                                "visible_metadata" if literal(value) else "dynamic")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or function_name(node.func) not in PY_GETTEXT:
            continue
        fn = function_name(node.func)
        surface, disposition = classify_python(node, parents)
        if path.name in {"install_fixtures.py", "demo_data.py", "sample_data.py"} and surface == "code_python":
            disposition = "source_data"
        expression = [k.value for k in node.keywords if k.arg in {"msg", "message"}]
        positional = 1 if fn == "pgettext" else 0
        expr = node.args[positional] if len(node.args) > positional else next(iter(expression), None)
        if expr is None:
            continue
        ctx = next((k.value for k in node.keywords if k.arg == "context"), None)
        if ctx is None and fn == "pgettext":
            ctx = node.args[0] if node.args else None
        if ctx is None and fn in {"N_", "frappe.N_"} and len(node.args) > 1:
            ctx = node.args[1]
        if ctx is None and len(node.args) > 2 and fn in {"_", "_lt", "frappe._", "frappe._lt"}:
            ctx = node.args[2]
        message = literal(expr)
        if disposition in {"observability", "source_data"}:
            message = message or "<computed>"
        elif not message or (ctx is not None and not isinstance(ctx, ast.Constant)):
            disposition, message = "dynamic", message or "<computed>"
        add(surface, f"line:{node.lineno}", message, literal(ctx) or "", disposition, normalize=True)


def read_javascript(path, add, native_js):
    text = path.read_text(encoding="utf-8-sig")
    for line, _, tokens in native_js(text):
        arguments = tokens if isinstance(tokens, tuple) else (tokens,)
        message = arguments[0]
        ctx = arguments[2] if len(arguments) > 2 else ""
        if message and not HTML_SYNTAX.search(message):
            add("code_client", f"line:{line}", message, ctx or "", "code_candidate")
    # Count clearly computed first arguments of direct, lexed __() calls. Does
    # not count every runtime value, and avoids matching JS comments or strings.
    prev = prev2 = None
    for token in tokenize(text, jsx=True, template_string=True):
        if token.type.endswith("comment"):
            continue
        if prev2 and prev and prev2.type == "name" and prev2.value == "__" and prev.value == "(":
            if token.type not in {"string", "template_string"} or "${" in token.value:
                if token.value != ")":
                    add("code_client", f"line:{prev2.lineno}", "<computed>", "", "dynamic")
        prev2, prev = prev, token


class VisibleHTML(HTMLParser):
    """Conservative raw HTML review bucket, never counted as a translated label."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tag = []
        self.items = []

    def handle_starttag(self, tag, attrs):
        if tag in HTML_VISUAL | HTML_INERT:
            self.tag.append(tag)
        if not set(self.tag) & HTML_INERT:
            for attr, v in attrs:
                if attr in {"aria-label", "placeholder", "title", "alt"} and v:
                    self.items.append((self.getpos()[0], f"{tag}.{attr}", v))

    def handle_endtag(self, tag):
        if tag in self.tag:
            self.tag = self.tag[:len(self.tag) - 1 - self.tag[::-1].index(tag)]

    def handle_data(self, data):
        if self.tag and not set(self.tag) & HTML_INERT and self.tag[-1] in HTML_VISUAL:
            self.items.append((self.getpos()[0], self.tag[-1], data.strip()))


def read_html(text, add, surface, reference=""):
    # Extract exact simple Jinja calls; native POT inventory separately retains
    # official extended templates, including contexts and generated includes.
    for match in JINJA_LITERAL.finditer(text):
        try:
            message = ast.literal_eval(match[1])
        except (ValueError, SyntaxError):
            continue
        add(surface, f"{reference}line:{text.count(chr(10), 0, match.start()) + 1}", message, "",
            "code_candidate", normalize=True)
    parser = VisibleHTML()
    parser.feed(text)
    for line, tag, candidate in parser.items:
        if candidate and LATIN.search(candidate):
            if not HTML_SYNTAX.search(candidate):
                treatment = "unwrapped_candidate"
            elif JINJA_LITERAL.search(candidate):
                continue
            else:
                treatment = "dynamic"
            add(surface, f"{reference}line:{line}/{tag}", unescape(candidate), "", treatment)


def structured(data, surface, add):
    if not isinstance(data, dict):
        return
    if data.get("doctype") == "List Filter":
        # Embedded presets live under doctype/<parent>/list_filter/, so path
        # matching alone mislabels their stored names as names of DocTypes.
        # Frappe list_filter_api.js:get_layout_label translates the plain
        # filter_name for standard layouts; never turn a user's text into PO.
        add("navigation", "name", data.get("name"), "", "internal_id")
        add("navigation", "filter_name", data.get("filter_name"), "",
            "visible_metadata" if data.get("is_standard") in (1, "1") else "source_data")
        return
    doctype = data.get("name", "")
    keys = {
        "form": ("name", "description"), "navigation": ("title", "label", "label_text", "description",
                    "chart_name", "document_type", "card_name"),
        "portal_form": ("title", "introduction_text", "success_title", "success_message", "button_label",
                        "list_title", "meta_title", "meta_description"),
        "report": ("report_name",), "print_template": ("name",),
    }[surface]
    for key in keys:
        value = data.get(key)
        # document_type is a Link storage target, not a human card label.
        treatment = "internal_id" if key == "document_type" else "visible_metadata"
        if surface == "form" and key == "name" and data.get("istable"):
            treatment = "conditional_hidden"
        if surface == "print_template":
            treatment = "code_candidate"
        add(surface, key, value, "", treatment)
    if surface in {"form", "portal_form", "report"}:
        fields = ("fields", "web_form_fields", "filters", "columns")
        for group in fields:
            for f in data.get(group, ()):
                if not isinstance(f, dict):
                    continue
                field, ft = f.get("fieldname"), f.get("fieldtype")
                ctx = doctype if group == "fields" and surface == "form" else ""
                treatment = "conditional_hidden" if f.get("hidden") else "visible_metadata"
                for key in ("label", "description", "placeholder"):
                    label_treatment = "internal_id" if key == "label" and ft == "HTML" else treatment
                    # Column and field use parent context. Section description and
                    # Select placeholders use the plain lookup at the pinned renderers.
                    plain = key == "placeholder" or key == "description" and ft == "Section Break"
                    add(surface, f"{group}/{field}/{key}", f.get(key), "" if plain else ctx, label_treatment)
                opts = f.get("options", "")
                if isinstance(opts, str):
                    if ft == "Select":
                        for value in opts.splitlines():
                            technical = field in CODED_SELECT or TECHNICAL_VALUE.fullmatch(value)
                            add(surface, f"{group}/{field}/option", value, f.get("context") or ctx,
                                "internal_id" if technical else treatment)
                    elif ft in {"Link", "Table", "Table MultiSelect", "Dynamic Link"}:
                        add(surface, f"{group}/{field}/linked_id", opts, "", "internal_id")
                    elif ft == "HTML" and opts:
                        # ControlHTML calls __ on the whole options string and then renders it.
                        # Individual HTML fragments aren't independently translatable keys here.
                        add(surface, f"{group}/{field}/html_options", opts, "", "code_candidate")
        for link in data.get("links", ()):
            if isinstance(link, dict):
                add(surface, f"connection/{link.get('link_doctype', '')}", link.get("group"))
    if surface == "navigation":
        for group in ("items", "links", "charts", "number_cards", "shortcuts", "quick_lists"):
            for i, item in enumerate(data.get(group, ())):
                if not isinstance(item, dict):
                    continue
                for key in ("label", "description", "format"):
                    add(surface, f"{group}/{i}/{key}", item.get(key))
        blocks = data.get("content")
        if isinstance(blocks, str) and blocks.startswith("["):
            for i, block in enumerate(json.loads(blocks)):
                if block.get("type") in {"header", "paragraph"}:
                    add(surface, f"content/{i}/text", block.get("data", {}).get("text"))
    if surface == "print_template" and isinstance(data.get("html"), str):
        read_html(data["html"], add, surface, "html/")


def walk_files(top):
    for directory, dirs, names in top.walk():
        dirs[:] = sorted(x for x in dirs if not x.startswith((".", "_")) and x not in EXCLUDE_DIRS)
        for name in sorted(names):
            if (not name.startswith((".", "test_")) and not name.endswith((".test.js", ".spec.js", ".min.js"))
                    and name != "package-lock.json"):
                path = directory / name
                if ("public/js/lib/" in path.relative_to(top).as_posix()
                        and path.name != "frappe-mobile-nav.js"):
                    continue
                if not path.is_symlink():
                    yield path


def read_sources(root, native_js, issues):
    sources = set()
    for app in APPS:
        app_root = root / app
        package = app_root / app
        module_file = package / "modules.txt"
        labels = {label.lower().replace(" ", "_"): label for label in
                  module_file.read_text(encoding="utf-8").splitlines()} if module_file.is_file() else {}
        for subtree in (package, app_root / "frontend"):
            if not subtree.is_dir():
                continue
            for path in walk_files(subtree):
                relative = path.relative_to(app_root)
                local = path.relative_to(subtree)
                area = local.parts[0] if len(local.parts) > 1 else "core"
                module = labels.get(area, area) if subtree == package else "frontend"
                def add(surface, reference, value, ctx="", disposition="visible_metadata", normalize=False):
                    if isinstance(value, str) and value.strip():
                        sources.add(Source(app, module, surface, relative.as_posix(), reference,
                                           value, ctx if isinstance(ctx, str) else "", disposition, normalize))
                extension = path.suffix
                try:
                    if extension == ".json":
                        category = next((v for d, v in STRUCTURES.items() if d in local.parts[:-1]), "")
                        if category:
                            data = json_file(path)
                            if isinstance(data, dict):
                                meta_module = data.get("module")
                                if isinstance(meta_module, str) and meta_module:
                                    module = meta_module
                                structured(data, category, add)
                    elif extension == ".py":
                        read_python(path, add, issues[app])
                    elif extension in {".js", ".ts", ".tsx", ".jsx", ".vue"}:
                        read_javascript(path, add, native_js)
                        if extension in {".vue", ".tsx", ".jsx"} or "templates" in local.parts:
                            read_html(path.read_text(encoding="utf-8-sig"), add, "template")
                    elif extension in {".html", ".htm"}:
                        kind = "print_template" if {"print_format", "print_formats"} & set(local.parts) else "portal_template"
                        read_html(path.read_text(encoding="utf-8-sig"), add, kind)
                except (UnicodeError, ValueError, TypeError) as error:
                    issues[app][type(error).__name__] += 1
    return sources


def from_official_pot(root, sources):
    # Published POT location baskets can contain obsolete/dropped entries, data
    # seed vocabularies, and UI keys already counted above. Keep this reference
    # in its own row group; never add these rows to the visible denominator.
    for app in APPS:
        path = root / app / app / "locale/main.pot"
        if path.is_file():
            for msg in read_catalog(path):
                if not msg.id or msg.pluralizable:
                    continue
                file, line = next(iter(msg.locations), (f"{app}/locale/main.pot", 0))
                sources.add(Source(app, "published_POT", "official_template", file, f"line:{line or 0}",
                                   msg.id, msg.context or "", "catalog_candidate"))


def classify_reviewed_non_prose(source):
    """Classify only pinned occurrences whose displayed values are not localized prose."""
    if source.app == "frappe":
        if source.disposition == "visible_metadata":
            if (source.path == "frappe/core/web_form/edit_profile/edit_profile.json"
                    and source.reference == "web_form_fields/time_zone/option"):
                # Includes aliases without "/" (e.g. UTC, Poland, W-SU). The
                # caption remains visible_metadata and the Select value remains exact.
                return replace(source, disposition="standard_timezone_id")
            if (source.path, source.reference, source.text) in FRAPPE_PRODUCT_NAMES:
                return replace(source, disposition="neutral_product_name")
        if (source.disposition == "code_candidate" and source.context == "Image Cropper"
                and source.path == "frappe/public/js/frappe/file_uploader/ImageCropper.vue"
                and source.text in {"1:1", "4:3", "16:9"}):
            return replace(source, disposition="raw_ratio_id")
    if (source.app == "erpnext" and source.disposition == "visible_metadata"
            and source.reference == "name" and ACCOUNT_CHART_PATH.fullmatch(source.path)):
        # The chart loader uses content["name"] as the raw lookup key.
        # This does not exclude any chart field label or ordinary Standard option.
        return replace(source, disposition="account_chart_id")
    return source


def inspect_sources(root, catalog, revisions, *, classify_technical=False):
    issues = {app: Counter() for app in APPS}
    native_js_file = root / "frappe/frappe/gettext/extractors/javascript.py"
    native_js = runpy.run_path(str(native_js_file))["extract_javascript"]
    sources = read_sources(root, native_js, issues)
    from_official_pot(root, sources)
    records = []
    for source in sorted(sources, key=lambda row: (row.app, row.module, row.path, row.surface,
                                                   row.reference, row.context, row.text, row.disposition)):
        if classify_technical:
            source = classify_reviewed_non_prose(source)
        status, hit, flags = catalog.resolve(source)
        records.append(asdict(source) | {"status": status, "origin": hit.app if hit else "",
                                         "russian": hit.text if hit else "", "flags": ",".join(flags)})
    return records, summary(records, issues, catalog, revisions, classify_technical=classify_technical)


def tally(items):
    return dict(sorted(Counter(items).items()))


def summary(rows, issues, catalog, revisions, *, classify_technical=False):
    visibility = defaultdict(list)
    for row in rows:
        if row["disposition"] == "visible_metadata":
            visibility[(row["app"], row["module"])].append(row["status"])
    visible = [row for row in rows if row["disposition"] == "visible_metadata"]
    visible_keys = {(row["app"], row["text"], row["context"]) for row in visible}
    gates = {
        "visible_missing": sum(r["status"] == "missing" for r in visible),
        "visible_placeholder_mismatch": sum(r["status"] == "placeholder_mismatch" for r in visible),
        "visible_no_cyrillic_review": sum(r["status"] == "no_cyrillic_review" for r in visible),
        "visible_effective_catalog_conflict": sum("catalog_disagreement" in r["flags"] for r in visible),
        "flat_key_collisions": sum(len(v) > 1 for v in catalog.key_shapes.values()),
        "dynamic_candidates": sum(r["disposition"] == "dynamic" for r in rows),
        "unwrapped_candidates": sum(r["disposition"] == "unwrapped_candidate" for r in rows),
        "scan_errors": sum(sum(v.values()) for v in issues.values()),
        "unmodeled_plural": sum(v["po_plural_not_modeled"] for v in catalog.counts.values()),
    }
    apps = {}
    for app in APPS:
        app_rows = [r for r in rows if r["app"] == app]
        apps[app] = {
            "by_disposition": tally(r["disposition"] for r in app_rows),
            "visible_metadata": tally(r["status"] for r in app_rows if r["disposition"] == "visible_metadata"),
            "visible_by_surface": tally(r["surface"] for r in app_rows if r["disposition"] == "visible_metadata"),
            "code_candidates": tally(r["status"] for r in app_rows if r["disposition"] == "code_candidate"),
            "visible_measured_modules": {
                module: tally(values) for (owner, module), values in sorted(visibility.items()) if owner == app
            },
            "scan_errors": dict(sorted(issues[app].items())),
        }
    report = {
        "schema": 2 if classify_technical else 1, "revisions": revisions, "catalog_layer_order": list(LAYER_ORDER),
        "catalog_counts": catalog.counts, "apps": apps, "visible_metadata_rows": len(visible),
        "visible_distinct_app_source_context_keys": len(visible_keys), "static_gates": gates,
        "static_gates_green": not any(gates.values()), "runtime_coverage_known": False,
    }
    if classify_technical:
        report["reviewed_non_prose"] = {
            "by_kind": tally(r["disposition"] for r in rows if r["disposition"] in REVIEWED_NON_PROSE),
            "by_app": {app: tally(r["disposition"] for r in rows
                                  if r["app"] == app and r["disposition"] in REVIEWED_NON_PROSE)
                       for app in APPS},
            "inputs_unchanged": True,
        }
    return report


def check_sources(source, revisions, archive_source):
    for app, sha in revisions.items():
        p = source / app
        if (p / ".git").exists():
            head = subprocess.check_output(["git", "-C", str(p), "rev-parse", "HEAD"], text=True).strip()
            dirty = subprocess.check_output(["git", "-C", str(p), "status", "--porcelain",
                                             "--untracked-files=all"], text=True)
            if head != sha or dirty:
                raise ValueError(f"{app}: not the clean locked commit {sha}")
        elif archive_source:
            # This marker is a declaration, not proof by itself. Use only the
            # codeload archive for the locked SHA (record its digest separately).
            if (p / ".pinned-source-revision").read_text().strip() != sha:
                raise ValueError(f"{app}: recorded archive revision does not match the stack lock")
        else:
            raise ValueError(f"{app}: expected the clean pinned Git checkout; see --archive-source")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apps", type=Path, help="Directory with four clean upstream app checkouts")
    parser.add_argument("--archive-source", action="store_true",
                        help="Explicitly accept declared archive origin in .pinned-source-revision")
    parser.add_argument("--local-po", type=Path, default=ROOT / "otkrytie/locale/ru.po")
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--rows", type=Path, help="Write all occurrence rows as a TSV (not committed)")
    parser.add_argument("--check-summary", type=Path)
    parser.add_argument("--classify-technical", action="store_true",
                        help="Report the revised prose-only scope; omit to reproduce historical schema 1")
    parser.add_argument("--require-complete", action="store_true",
                        help="Exit nonzero for unresolved static gates; no runtime claim even if green")
    args = parser.parse_args()
    lock = json_file(ROOT / "deploy/stack.lock.json")
    revisions = {app: lock["apps"][app]["commit"] for app in APPS}
    check_sources(args.apps, revisions, args.archive_source)
    catalog = Catalogue()
    for app in APPS:
        catalog.load(app, args.apps / app / app)
    if not args.local_po.is_file():
        raise ValueError("Pass the exact project Russian PO used for this measurement")
    catalog.load("otkrytie", ROOT / "otkrytie", direct_po=args.local_po)
    rows, report = inspect_sources(args.apps, catalog, revisions, classify_technical=args.classify_technical)
    serialized = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if args.rows:
        with args.rows.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, list(rows[0]), delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    if args.summary:
        args.summary.write_text(serialized, encoding="utf-8")
    elif not args.check_summary:
        sys.stdout.write(serialized)
    if args.check_summary and args.check_summary.read_text(encoding="utf-8") != serialized:
        raise SystemExit("Summary drift: inspect app versions, catalogue order and coverage before updating")
    if args.require_complete and not report["static_gates_green"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
