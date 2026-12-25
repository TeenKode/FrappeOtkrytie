"""Local, read-only check of an add-only Student.guardians Data Import draft.

Never run the importer, write a File, or print identifiers/field values. This
is a preflight for one narrow native workflow, not a general import validator.
"""
import csv
import io
import json
from collections import defaultdict
from pathlib import Path

import frappe

from .education import _baseline, _skip_enabled

LIMIT_BYTES = 256 * 1024
LIMIT_ROWS = 1000
NEEDED = {"name", "guardians.name", "guardians.guardian"}
OPTIONAL = {"guardians.relation"}


# Machine-readable codes plus a short action for the Russian-speaking operator.
ADVICE = {
    "draft_required": "Нужен точный ID сохранённого черновика «Импорт данных».",
    "unsupported_draft": "Создайте новый черновик обновления Student без сопоставлений, пропуска строк и истории запуска. Оставьте рассылку выключенной.",
    "account_creation_enabled": "Сохранение Student может создать учётную запись. Не запускайте импорт в этом режиме.",
    "unsupported_schema": "Настройки импорта или полей отличаются от проверенной версии. Остановитесь и проверьте настройки на копии.",
    "private_attachment_required": "Прикрепите к этому черновику отдельный приватный файл .csv. Публичные и внешние ссылки не подходят.",
    "file_limit": "Разделите партию по ученикам. Не разрывайте строки одной семьи между файлами.",
    "columns": "Оставьте ID ученика, ID строки представителя, ID представителя и, при необходимости, родство. Уберите повторы и лишние столбцы.",
    "empty_file": "В файле нужны шапка и хотя бы одна строка связи.",
    "invalid_csv": "Сохраните CSV в UTF-8 с запятыми. Проверьте число ячеек, кавычки и отсутствие пустых строк.",
    "invalid_id": "Скопируйте ID из свежей выгрузки, не подставляйте ФИО.",
    "student_required": "Первая строка семьи должна содержать ID ученика.",
    "repeated_student": "Соберите строки одного ученика подряд. Поставьте его ID только в первой строке.",
    "guardian_required": "Укажите ID представителя в каждой строке. Не вводите вместо него ФИО.",
    "relation_value": "Используйте штатное значение Mother, Father или Others либо оставьте ячейку пустой.",
    "unknown_student": "Сверьте ID ученика со свежей выгрузкой этого сайта, включая регистр и начальные нули.",
    "unknown_guardian": "Сверьте ID представителя с сохранённой карточкой на этом сайте.",
    "duplicate_guardian": "Один представитель указан дважды у одного ученика. Сверьте строки с выгрузкой.",
    "unknown_child_row": "ID прежней строки не найден у этого ученика. У новой строки этот ID должен быть пуст.",
    "would_change_link": "Меняется представитель или прежний тип родства. Эта проверка допускает только добавление.",
    "would_remove_or_recreate": "Не хватает прежней строки с исходным ID. Верните все строки этого ученика из свежей выгрузки.",
    "would_reorder": "Верните прежние строки в порядке исходной выгрузки.",
    "ambiguous_child_rows": "Положение или принадлежность сохранённых строк неоднозначны. Сначала проверьте карточку на копии.",
}


class _Blocked(Exception):
    def __init__(self, code, row=None):
        self.issue = {"code": code}
        if row is not None:
            self.issue["row"] = row


def _blank_options(raw, keys):
    if not raw:
        return True
    try:
        values = json.loads(raw)
    except (TypeError, ValueError):
        return False
    return isinstance(values, dict) and all(k in keys and v == {} for k, v in values.items())


def _draft(key):
    if not isinstance(key, str) or not 0 < len(key) <= 140:
        raise _Blocked("draft_required")
    if frappe.db.get_value("Data Import", key, "name") != key:
        raise _Blocked("draft_required")
    d = frappe.get_doc("Data Import", key)
    if (d.reference_doctype != "Student" or d.import_type != "Update Existing Records"
            or d.status != "Pending" or d.docstatus or d.google_sheets_url or d.submit_after_import
            or not d.mute_emails or d.custom_delimiters or d.use_csv_sniffer or d.value_mappings
            or d.skipped_rows or d.template_warnings or not _blank_options(d.tree_parent_overrides, ())
            or not _blank_options(d.template_options, ("column_to_field_map", "column_to_date_format_map"))
            or frappe.db.exists("Data Import Log", {"data_import": key})):
        raise _Blocked("unsupported_draft")
    return d


def _content(d):
    url = d.import_file or ""
    prefix = "/private/files/"
    filename = url.removeprefix(prefix)
    if (not url.startswith(prefix) or not filename.endswith(".csv")
            or "/" in filename or "\\" in filename or any(ord(c) < 32 for c in filename)):
        raise _Blocked("private_attachment_required")
    files = frappe.get_all("File", filters={"file_url": url}, limit_page_length=2,
                           fields=["attached_to_doctype", "attached_to_name", "attached_to_field",
                                   "is_private", "is_folder", "file_url", "file_name"])
    if len(files) != 1:
        raise _Blocked("private_attachment_required")
    f = files[0]
    if (not f.is_private or f.is_folder or f.file_url != url or not f.file_name.endswith(".csv")
            or f.attached_to_doctype != "Data Import" or f.attached_to_name != d.name
            or f.attached_to_field not in (None, "", "import_file")):
        raise _Blocked("private_attachment_required")
    root = Path(frappe.get_site_path("private", "files"))
    path = root / filename
    if path.is_symlink() or not path.is_file() or path.resolve().parent != root.resolve():
        raise _Blocked("private_attachment_required")
    with path.open("rb") as stream:
        content = stream.read(LIMIT_BYTES + 1)
    if len(content) > LIMIT_BYTES:
        raise _Blocked("file_limit")
    return content.decode("utf-8-sig")


def _native_schema():
    from frappe.core.doctype.data_import.importer import get_id_field

    for dt in ("Student", "Student Guardian", "Guardian"):
        meta = frappe.get_meta(dt, cached=False)
        if (bool(meta.istable) != (dt == "Student Guardian") or meta.is_virtual or meta.issingle
                or (dt != "Guardian" and get_id_field(dt).fieldname != "name")):
            raise _Blocked("unsupported_schema")
    specs = (("Student", "guardians", "Table", "Student Guardian"),
             ("Student Guardian", "guardian", "Link", "Guardian"),
             ("Student Guardian", "relation", "Select", "\nMother\nFather\nOthers"))
    for dt, field, kind, options in specs:
        df = frappe.get_meta(dt).get_field(field)
        if not df or df.is_virtual or df.fieldtype != kind or df.options != options:
            raise _Blocked("unsupported_schema")
    providers = frappe.get_hooks("data_import_providers")
    if isinstance(providers, dict) and providers.get("Student"):
        raise _Blocked("unsupported_schema")


def _header(headers):
    from frappe.core.doctype.data_import.importer import get_df_for_column_header

    fields = []
    for label in headers:
        df = get_df_for_column_header("Student", label)
        if not df:
            raise _Blocked("columns", 1)
        if df.parent == "Student":
            field = df.fieldname
        elif df.parent == "Student Guardian" and df.get("child_table_df") and df.child_table_df.fieldname == "guardians":
            field = "guardians." + df.fieldname
        else:
            raise _Blocked("columns", 1)
        fields.append(field)
    keys = set(fields)
    if len(keys) != len(fields) or not NEEDED <= keys <= NEEDED | OPTIONAL:
        raise _Blocked("columns", 1)
    return fields


def _read_rows(content):
    from frappe.utils.csvutils import read_csv_content

    # Narrow the native permissive CSV dialect to a single-line UTF-8 template.
    # The native reader handles Frappe's spreadsheet formula escaping and blanks.
    strict = csv.reader(io.StringIO(content, newline=""), strict=True)
    width = None
    seen = 0
    for line, values in enumerate(strict, 1):
        if line > LIMIT_ROWS + 1:
            raise _Blocked("file_limit")
        if width is None:
            width = len(values)
            if width not in (3, 4):
                raise _Blocked("columns", 1)
        if (len(values) != width or strict.line_num != line or not any(v.strip() for v in values)
                or any(any(ord(c) < 32 or ord(c) == 127 for c in v) for v in values)):
            raise _Blocked("invalid_csv", line)
        seen += 1
    if seen < 2:
        raise _Blocked("empty_file")
    native = read_csv_content(content)
    if len(native) != seen or any(len(values) != width for values in native):
        raise _Blocked("invalid_csv")
    fields = _header(native[0])
    return [dict(zip(fields, values, strict=True)) for values in native[1:]]


def _groups(rows):
    groups = {}
    parent = None
    for n, record in enumerate(rows, 2):
        student, child, guardian = (record[k] for k in ("name", "guardians.name", "guardians.guardian"))
        relation = record.get("guardians.relation")
        if any(v and len(v) > 140 for v in (student, child, guardian)):
            raise _Blocked("invalid_id", n)
        if student:
            if student in groups:
                raise _Blocked("repeated_student", n)
            groups[student] = []
            parent = student
        if not parent:
            raise _Blocked("student_required", n)
        # This subset requires an explicit guardian ID even where native
        # import could infer one from the existing child row ID.
        if not guardian:
            raise _Blocked("guardian_required", n)
        if relation and relation not in ("Mother", "Father", "Others"):
            raise _Blocked("relation_value", n)
        groups[parent].append((n, child, guardian, relation))
    return groups


def _load(groups):
    guardians = sorted({guardian for rows in groups.values() for _, _, guardian, _ in rows})
    def ids(dt, values):
        return set(frappe.get_all(dt, filters={"name": ["in", values]}, pluck="name", limit_page_length=0))
    students = ids("Student", list(groups))
    actual_guardians = ids("Guardian", guardians)
    existing = defaultdict(list)
    current = frappe.get_all("Student Guardian", filters={"parent": ["in", list(groups)],
                             "parenttype": "Student", "parentfield": "guardians"},
                             fields=["name", "parent", "parenttype", "parentfield", "guardian", "relation", "idx"],
                             order_by="parent asc, idx asc, name asc", limit_page_length=LIMIT_ROWS + 1)
    if len(current) > LIMIT_ROWS:
        raise _Blocked("file_limit")
    for row in current:
        if (row.parent not in groups or row.parenttype != "Student" or row.parentfield != "guardians"
                or row.idx != len(existing[row.parent]) + 1):
            raise _Blocked("ambiguous_child_rows")
        existing[row.parent].append(row)
    return students, actual_guardians, existing


def _compare(groups, students, guardians, existing):
    kept = added = unchanged = 0
    for parent, rows in groups.items():
        start_added = added
        first = rows[0][0]
        if parent not in students:
            raise _Blocked("unknown_student", first)
        old = {r["name"]: r for r in existing.get(parent, [])}
        previous = []
        new_row_seen = False
        seen = set()
        for line, child, guardian, relation in rows:
            if guardian not in guardians:
                raise _Blocked("unknown_guardian", line)
            if guardian in seen:
                raise _Blocked("duplicate_guardian", line)
            seen.add(guardian)
            if child:
                if new_row_seen:
                    raise _Blocked("would_reorder", line)
                before = old.get(child)
                if not before:
                    raise _Blocked("unknown_child_row", line)
                if before["guardian"] != guardian or (relation and relation != before["relation"]):
                    raise _Blocked("would_change_link", line)
                previous.append(child)
                kept += 1
            else:
                new_row_seen = True
                added += 1
        if set(previous) != set(old):
            raise _Blocked("would_remove_or_recreate", first)
        if previous != list(old):
            raise _Blocked("would_reorder", first)
        unchanged += int(added == start_added)
    return kept, added, unchanged


def review_guardian_update(data_import):
    """Check a saved private draft; no whitelisted endpoint and no automatic import."""
    _baseline()  # Authorization and pinned versions before looking at any draft.
    result = {"read_only": True, "status": "blocked", "rows_checked": 0, "students_checked": 0,
              "links_kept": 0, "links_added": 0, "students_unchanged": 0, "issues": []}
    try:
        d = _draft(data_import)
        if not _skip_enabled():
            raise _Blocked("account_creation_enabled")
        _native_schema()
        rows = _read_rows(_content(d))
        groups = _groups(rows)
        result.update(rows_checked=len(rows), students_checked=len(groups))
        kept, added, unchanged = _compare(groups, *_load(groups))
    except _Blocked as e:
        result["issues"] = [e.issue]
    except (csv.Error, UnicodeError, OSError):
        result["issues"] = [{"code": "invalid_csv"}]
    else:
        result.update(status="reviewed", links_kept=kept, links_added=added, students_unchanged=unchanged)
    result["hint_ru"] = (ADVICE[result["issues"][0]["code"]] if result["issues"] else
                         "Состав связей проверен. Импорт не запущен. Сверьте штатный предпросмотр на копии сайта.")
    if result["status"] == "reviewed" and not result["links_added"]:
        result["hint_ru"] = "Новых связей нет. Не запускайте импорт."
    elif result["students_unchanged"]:
        result["hint_ru"] = "Исключите целиком учеников без изменений, иначе штатный импорт может завершиться частично. Затем повторите проверку."
    return result
