"""Exact native Desk readiness, without logging document names, labels or page contents."""
from playwright.sync_api import Error as BrowserError


STUDENT_LIST = """lang => {
    const f = window.frappe, r = f?.get_route?.() || [];
    return !!f?.boot?.sysdefaults?.setup_complete && f.boot.lang === lang &&
        r[0] === 'List' && r[1] === 'Student' && window.cur_list?.doctype === 'Student';
}"""
OPEN_NEW = """async dt => {
    await frappe.model.with_doctype(dt);
    const name = frappe.model.get_new_doc(dt).name;
    await frappe.set_route('Form', dt, name);
    return name;
}"""
# get_route() is updated before render() finishes. A matching route alone
# doesn't identify the active form, the unsaved document, or the live control.
EXACT = """([dt,name,field,en,ru,lang]) => {
    const f = window.frappe, r = f?.get_route?.() || [], frm = window.cur_frm;
    const label = frm?.fields_dict?.[field]?.label_span;
    return !!name && f?.boot?.lang === lang && r.length === 3 &&
        r[0] === 'Form' && r[1] === dt && r[2] === name &&
        frm?.doctype === dt && frm.doc?.name === name && !!frm.doc?.__islocal &&
        !!label?.isConnected && label.textContent.trim() === (lang === 'ru' ? ru : en);
}"""
STATE = """([dt,name,field,en,ru]) => {
    const f = window.frappe, r = f?.get_route?.() || [], frm = window.cur_frm;
    const control = frm?.fields_dict?.[field], label = control?.label_span;
    const classify = s => s === en && en ? 'en' : s === ru && ru ? 'ru' : 'other';
    return {
        boot: !!f?.boot?.sysdefaults?.setup_complete,
        lang: ['en','ru'].includes(f?.boot?.lang) ? f.boot.lang : 'other',
        route: ['Form','List'].includes(r[0]) ? r[0] : 'other',
        routeType: r[1] === dt, routeDoc: !!name && r[2] === name,
        list: window.cur_list?.doctype === 'Student', form: frm?.doctype === dt,
        doc: !!name && frm?.doc?.name === name, local: !!frm?.doc?.__islocal,
        control: !!control, connected: !!label?.isConnected,
        label: classify(label?.textContent?.trim()),
        lookup: classify(en && typeof window.__ === 'function' ? window.__(en, null, dt) : undefined)
    };
}"""


def diagnosis(page, args):
    # If the page/context was lost, never propagate Playwright's original
    # traceback (it may include remote URLs or runtime error details).
    try:
        return page.evaluate(STATE, args)
    except BrowserError:
        return {"page": "unavailable"}


def ready_list(page, lang):
    args = ["Student", "", "", "", ""]
    try:
        page.wait_for_function(STUDENT_LIST, arg=lang)
    except BrowserError:
        raise RuntimeError(f"Student list not ready ({lang}): {diagnosis(page, args)}") from None


def open_document(page, dt):
    try:
        return page.evaluate(OPEN_NEW, dt)
    except BrowserError:
        raise RuntimeError(f"Cannot open unsaved {dt}: {diagnosis(page, [dt,'','','',''])}") from None


def exact_label(page, dt, name, field, english, russian, lang):
    args = [dt, name, field, english, russian, lang]
    try:
        page.wait_for_function(EXACT, arg=args)
    except BrowserError:
        raise RuntimeError(f"Wrong form or field label ({lang}, {dt}.{field}): {diagnosis(page,args)}") from None
