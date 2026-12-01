"""Расписание мероприятия (с сайта через events/get_plan или из файла «festival_plan.xls»)
и сквозная нумерация по нему."""

import copy
import datetime
import html
import json
import os
import re
import threading
import time
from collections import OrderedDict

ROW_RE = re.compile(r'<tr([^>]*)>(.*?)</tr>', re.S | re.I)
CELL_RE = re.compile(r'<td([^>]*)>(.*?)</td>', re.S | re.I)
ITEM_RE = re.compile(r'^([A-Za-zА-Яа-яЁё]+)\s+(\d+)\s*[,.]\s*(.*)$', re.S)
DATE_RE = re.compile(r'^\d{1,2}\.\d{1,2}\.\d{2,4}$')


def _text(cell):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', cell))).strip()


def _norm(s):
    return re.sub(r'[\s.]+', ' ', (s or '').lower().replace('ё', 'е')).strip()


def parse(content):
    """HTML-таблица расписания → список строк {time, kind, text, code, num, title}."""
    text = content.decode('utf-8-sig', errors='replace') if isinstance(content, bytes) else content
    rows = []
    for attr, tr in ROW_RE.findall(text):
        cells = CELL_RE.findall(tr)
        if len(cells) < 2:
            continue
        t, val = _text(cells[0][1]), _text(cells[1][1])
        bold = '<b' in cells[1][1].lower()
        colored = 'background' in attr.lower()
        row = {'time': t, 'text': val, 'kind': 'info', 'code': '', 'num': '', 'title': ''}
        m = ITEM_RE.match(val)
        if not bold and m:
            row.update(kind='item', code=m.group(1), num=m.group(2), title=m.group(3).strip())
        elif colored and DATE_RE.match(t):
            row.update(kind='day', title=val, date=t)
        elif colored:
            row.update(kind='info', title=val)  # «Место» и прочие служебные строки
        elif re.match(r'^\d+\s*блок', val, re.I):
            row.update(kind='block', title=val)
        elif 'перерыв' in val.lower():
            row.update(kind='break', title=val)
        else:
            row.update(kind='header' if bold else 'info', title=val)
        rows.append(row)
    if not any(r['kind'] == 'item' for r in rows):
        raise ValueError('в файле не найдено ни одного номера вида «scn 14, …». Это точно расписание с cosplay2?')
    return rows


def _hhmm(ms):
    # сайт хранит «время на часах» как UTC: 11:50 по программе = 11:50 UTC
    return datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc).strftime('%H:%M') if ms else ''


def from_site(tree):
    """Дерево из events/get_plan (день → место → события/номинации → заявки) → строки как у parse()."""
    rows = []

    def add(kind, node, **kw):
        row = {'time': _hhmm(node.get('time_start')), 'text': node.get('title') or '', 'kind': kind,
               'code': '', 'num': '', 'title': node.get('title') or '', 'uid': node.get('uid')}
        row.update(kw)
        rows.append(row)

    def walk(nodes):
        for n in nodes or []:
            t = n.get('type')
            if t == 'day':
                date = datetime.datetime.fromtimestamp(n['date_start'] / 1000, datetime.timezone.utc).strftime('%d.%m.%y') if n.get('date_start') else ''
                add('day', n, date=date, time=date)
            elif t == 'place':
                add('info', n)
            elif t == 'topic':
                add('header', n, topic_id=n.get('topic_id'), renamed=False)
            elif t == 'break':
                add('break', n)
            elif t == 'event':
                kind = 'block' if re.match(r'^\d+\s*блок', n.get('title') or '', re.I) else 'header'
                add(kind, n)
            elif t == 'request':
                m = ITEM_RE.match(n.get('title') or '')
                add('item', n, code=n.get('card_code') or (m.group(1) if m else ''),
                    num=m.group(2) if m else '', title=m.group(3).strip() if m else (n.get('title') or ''),
                    request_id=n.get('request_id'))
            walk(n.get('nodes'))
    walk(tree)
    if not any(r['kind'] == 'item' for r in rows):
        raise ValueError('на сайте расписание пустое — в нём нет ни одного номера')
    return rows


def apply_overrides(rows, ov):
    """Поверх свежего расписания с сайта — только снятые номера (снятие живёт в программе, на сайт не уходит).
    Порядок, названия и состав расписания правятся в конструкторе и приходят с сайта."""
    withdrawn = set((ov or {}).get('withdrawn', []))
    for r in rows:
        if r['kind'] == 'item':
            r['withdrawn'] = r.get('request_id') in withdrawn
    return rows


def link(rows, store, start=1, pad=3):
    """Проставляет сквозной номер, заявку и номинацию каждой строке-номеру."""
    topics = {(t.get('card_code') or '').lower(): t for t in store.topics()}
    by_code = {}
    for r in store.requests():
        by_code[((r['card_code'] or '').lower(), str(r['voting_number'] or ''))] = r
    day = ''
    header = ''
    for row in rows:
        if row['kind'] == 'day':
            day = row['title']
        if row['kind'] == 'header':
            header = row['title']
            if not row.get('renamed'):  # переименованный вручную заголовок сохраняет свою номинацию
                t = next((t for t in topics.values() if _norm(t.get('title')) == _norm(header)), None)
                row['topic_id'] = t['id'] if t else None
        row['day'] = day
        if row['kind'] != 'item':
            continue
        t = topics.get(row['code'].lower())
        req = by_code.get((row['code'].lower(), row['num']))
        row['topic_id'] = t['id'] if t else None
        row['nom'] = (t or {}).get('title') or header
        row['request_id'] = req['id'] if req else None
        row['status'] = req['status'] if req else None
    return renumber(rows, start, pad)


def renumber(rows, start=1, pad=3, fixed=None):
    """Сквозные номера по порядку расписания.
    Без фиксации снятый номер сохраняет своё место — номера остальных не сдвигаются.
    С фиксацией (fixed: {request_id: номер}) зафиксированные номера не меняются при переносах и снятиях,
    новые заявки получают следующий свободный номер, а снятые без зафиксированного номера — никакого."""
    fixed = fixed or {}
    seq = max([start - 1] + list(fixed.values())) + 1 if fixed else start
    for row in rows:
        if row['kind'] != 'item':
            continue
        rid = row.get('request_id')
        if rid in fixed:
            row['seq'] = str(fixed[rid]).zfill(pad)
        elif fixed and row.get('withdrawn'):
            row['seq'] = ''
        else:
            row['seq'] = str(seq).zfill(pad)
            seq += 1
    return rows


def renumber_plan(plan, rows=None):
    return renumber(plan['rows'] if rows is None else rows, plan.get('start', 1), plan.get('pad', 3), fixed(plan))


def edit(plan, op, index=0):
    """Действия во вкладке «Программа»: снять/вернуть номер (только в программе) и нумерация.
    Порядок и состав расписания меняются в конструкторе."""
    rows = plan['rows']
    ov = plan.setdefault('overrides', {})
    if op in ('withdraw', 'restore'):
        if not 0 <= index < len(rows) or rows[index]['kind'] != 'item':
            raise ValueError('Снять можно только номер')
        row = rows[index]
        row['withdrawn'] = op == 'withdraw'
        off = set(ov.get('withdrawn', []))
        if row.get('request_id'):
            (off.add if row['withdrawn'] else off.discard)(row['request_id'])
        ov['withdrawn'] = sorted(off)
    elif op == 'withdraw_site':  # вычеркнуть всех, кого сняли на сайте
        for r in rows:
            if r['kind'] == 'item' and r.get('status') and r['status'] != 'approved':
                r['withdrawn'] = True
        ov['withdrawn'] = sorted({r['request_id'] for r in rows if r.get('withdrawn') and r.get('request_id')})
    elif op == 'fix':  # заморозить номера такими, как сейчас
        ov['fixed_seq'] = {str(r['request_id']): int(r['seq']) for r in rows
                           if r['kind'] == 'item' and r.get('request_id') and str(r.get('seq') or '').isdigit()}
    elif op == 'refix':  # пронумеровать заново по нынешнему порядку, без снятых, и заморозить
        ov.pop('fixed_seq', None)
        fresh = [dict(r) for r in rows]
        n = plan.get('start', 1)
        for r in fresh:
            if r['kind'] == 'item' and r.get('request_id') and not r.get('withdrawn'):
                r['seq'] = n
                n += 1
        ov['fixed_seq'] = {str(r['request_id']): r['seq'] for r in fresh if r['kind'] == 'item' and isinstance(r.get('seq'), int)}
    elif op == 'unfix':
        ov.pop('fixed_seq', None)
    elif op == 'clear_note':
        plan['note'] = None
    else:
        raise ValueError('Неизвестное действие')
    renumber_plan(plan)
    return plan


def fixed(plan):
    """{request_id: сквозной номер}, зафиксированные кнопкой «Зафиксировать номера»."""
    return {int(k): int(v) for k, v in (((plan or {}).get('overrides') or {}).get('fixed_seq') or {}).items()}


LEGACY = ('swaps', 'swaps_base', 'moves', 'renamed', 'deleted', 'compacted')


def migrate(plan):
    """Старые локальные правки программы (перестановки, переносы, скрытые и переименованные строки,
    «пересчёт без снятых») больше не используются: расписание правится в конструкторе. Пересчёт без
    снятых превращается в зафиксированные номера, чтобы номера не поменялись. Возвращает True, если что-то менялось."""
    ov = (plan or {}).get('overrides') or {}
    old = {k: ov.pop(k) for k in LEGACY if k in ov}
    for k in ('site_order',):
        plan.pop(k, None)
    if not old:
        return False
    lost = len(old.get('swaps') or []) + len(old.get('moves') or []) + len(old.get('renamed') or {}) + len(old.get('deleted') or [])
    if old.get('compacted') and not ov.get('fixed_seq'):
        ov['fixed_seq'] = {str(r['request_id']): int(r['seq']) for r in plan.get('rows', [])
                           if r['kind'] == 'item' and r.get('request_id') and str(r.get('seq') or '').isdigit()}
    if lost:
        plan['note'] = ('Расписание теперь меняется только в конструкторе. Ваши прежние правки программы на этом '
                        'компьютере (%d: перестановки, переносы, скрытые или переименованные строки) больше не применяются — '
                        'программа показывает расписание как на сайте. Если они нужны, сделайте их в «Конструкторе расписания» '
                        'и выгрузите на сайт.' % lost)
    plan['overrides'] = ov
    return True


def withdrawn(plan):
    return {r['request_id'] for r in (plan or {}).get('rows', []) if r.get('withdrawn') and r.get('request_id')}


def path(data_dir, event):
    return os.path.join(data_dir, event, 'plan.json')


_PLAN_LOCK = threading.Lock()
_PLAN_CACHE = {}


def save(data_dir, event, rows, filename, start=1, pad=3, keep=True, imported_at=None, source='file', overrides=None,
         extra=None):
    os.makedirs(os.path.join(data_dir, event), exist_ok=True)
    data = dict(extra or {})  # site_order, note и прочее, что не входит в основные поля
    data.update({'filename': filename, 'imported_at': imported_at or time.strftime('%Y-%m-%d %H:%M'),
                 'start': start, 'pad': pad, 'keep': keep, 'source': source, 'overrides': overrides or {}, 'rows': rows})
    p = path(data_dir, event)
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    with _PLAN_LOCK:
        _PLAN_CACHE.clear()
    return data


def load(data_dir, event):
    p = path(data_dir, event)
    try:
        st = os.stat(p)
        key = (p, st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    with _PLAN_LOCK:
        cached = _PLAN_CACHE.get(key)
    if cached is not None:
        return copy.deepcopy(cached)
    try:
        with open(p, encoding='utf-8') as f:
            plan = json.load(f)
    except (OSError, ValueError):
        return None
    if migrate(plan):  # старый формат переводим в памяти; на диск он попадёт со следующим сохранением
        renumber_plan(plan)
    with _PLAN_LOCK:
        _PLAN_CACHE.clear()
        _PLAN_CACHE[key] = plan
    return copy.deepcopy(plan)


def numbering(plan):
    """{request_id: {'seq', 'time', 'title', 'day'}} для подстановки сквозных номеров по всей программе."""
    out = {}
    for row in (plan or {}).get('rows', []):
        if row['kind'] == 'item' and row.get('request_id') and not row.get('withdrawn') and row['request_id'] not in out:
            out[row['request_id']] = {'seq': row['seq'], 'time': row['time'], 'title': row['title'], 'day': row.get('day', '')}
    return out


def summary(plan, store):
    rows = plan['rows']
    off = [r for r in rows if r['kind'] == 'item' and r.get('withdrawn')]
    items = [r for r in rows if r['kind'] == 'item' and not r.get('withdrawn')]
    unmatched = [r for r in items if not r.get('request_id')]
    in_plan = {r['request_id'] for r in items if r.get('request_id')}
    gone = {r['request_id'] for r in off}
    missing = [r for r in store.requests(statuses=['approved'], include_withdrawn=True)
               if float(r['default_duration'] or 0) > 0 and r['id'] not in in_plan and r['id'] not in gone]
    noms = OrderedDict()
    for r in items:
        key = r.get('topic_id') or r['code']
        noms.setdefault(key, {'topic_id': r.get('topic_id'), 'code': r['code'], 'title': r.get('nom') or r['code'], 'n': 0})
        noms[key]['n'] += 1
    return {
        'filename': plan.get('filename'), 'imported_at': plan.get('imported_at'),
        'start': plan.get('start', 1), 'pad': plan.get('pad', 3), 'keep': plan.get('keep', True),
        'source': plan.get('source', 'file'),
        'note': plan.get('note'),
        'fixed': len(fixed(plan)),
        'items': len(items), 'matched': len(items) - len(unmatched),
        'unmatched': ['%s %s' % (r['code'], r['num']) for r in unmatched],
        'missing': ['%s %s · %s' % (r['card_code'], r['voting_number'] or '—', r['voting_title'] or '') for r in missing],
        'days': list(OrderedDict.fromkeys(r.get('day') for r in rows if r.get('day'))),
        'noms': list(noms.values()),
        'not_approved': ['%s %s' % (r['code'], r['num']) for r in items if r.get('status') and r['status'] != 'approved'],
        'withdrawn': len(off),
        'withdrawn_numbered': sum(1 for r in off if r.get('seq')),
    }


def resave(data_dir, event, plan, rows=None, **changes):
    """Сохранить план, не теряя его настроек."""
    p = dict(plan, **changes)
    extra = {k: v for k, v in p.items() if k not in ('filename', 'imported_at', 'start', 'pad', 'keep', 'source', 'overrides', 'rows')}
    save(data_dir, event, rows if rows is not None else p['rows'], p.get('filename'), p.get('start', 1), p.get('pad', 3),
         p.get('keep', True), p.get('imported_at'), p.get('source', 'file'), p.get('overrides'), extra)
