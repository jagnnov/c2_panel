"""«Что изменилось»: сравнение текущей базы с прошлой версией (отметка «Просмотрено» или резервная копия)."""

import json
import os
import shutil
import sqlite3
import time
from collections import defaultdict

from db import status_label

SEEN = 'seen.db'  # снимок базы на момент последнего «Просмотрено»
MAX_FIELDS = 8    # больше изменённых полей в одной заявке показываем как «и ещё N»
_CACHE = {}


def _short(v, n=70):
    v = ' '.join(str(v if v is not None else '').split())
    return v if len(v) <= n else v[:n - 1] + '…'


def _file_name(v):
    try:
        j = json.loads(v)
    except (TypeError, ValueError):
        return _short(v, 50)
    if not isinstance(j, dict):
        return _short(v, 50)
    return _short(j.get('link') or j.get('origname') or j.get('name') or j.get('filename') or '', 50)


def _load(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        topics = {r['id']: (r['card_code'] or '', r['title'] or '') for r in db.execute('SELECT * FROM list')}
        reqs = {r['id']: dict(r) for r in db.execute('SELECT * FROM requests')}
        vals = defaultdict(lambda: defaultdict(list))  # request_id → (секция, поле) → [значения]
        types = {}
        for r in db.execute('SELECT request_id, request_section_id, section_title, title, value, type FROM [values]'):
            key = (r['request_section_id'], r['title'] or '')
            if r['value'] not in (None, ''):
                vals[r['request_id']][key].append(str(r['value']))
            types[(r['request_id'],) + key] = (r['type'] or '', r['section_title'] or '')
        synced = (db.execute("SELECT value FROM settings WHERE key = '_synced_at'").fetchone() or [None])[0]
    finally:
        db.close()
    return {'topics': topics, 'reqs': reqs, 'vals': vals, 'types': types, 'synced': synced}


def _label(r, topics):
    code = topics.get(r.get('topic_id'), ('', ''))[0]
    num = '%s %s' % (code, r.get('voting_number') or '') if r.get('voting_number') else '%s №%s' % (code, r.get('number') or '')
    return num.strip()


def diff(old_path, new_path):
    key = (old_path, os.path.getmtime(old_path), new_path, os.path.getmtime(new_path))
    if _CACHE.get('key') == key:
        return _CACHE['value']
    old, new = _load(old_path), _load(new_path)
    items = []
    for rid, r in new['reqs'].items():
        o = old['reqs'].get(rid)
        base = {'id': rid, 'code': _label(r, new['topics']), 'title': r.get('voting_title') or '',
                'nom': new['topics'].get(r.get('topic_id'), ('', ''))[1], 'status': r.get('status'),
                'status_label': status_label(r.get('status')), 'update_time': r.get('update_time') or ''}
        if o is None:
            items.append(dict(base, kind='new', changes=[{'type': 'new', 'text': 'Новая заявка (%s)' % base['status_label']}]))
            continue
        ch = []
        if o.get('status') != r.get('status'):
            ch.append({'type': 'status', 'text': 'Статус: %s → %s' % (status_label(o.get('status')), base['status_label']),
                       'from': o.get('status'), 'to': r.get('status')})
        if (o.get('voting_title') or '') != (r.get('voting_title') or ''):
            ch.append({'type': 'title', 'text': 'Название: «%s» → «%s»' % (_short(o.get('voting_title')), _short(r.get('voting_title')))})
        if o.get('topic_id') != r.get('topic_id'):
            ch.append({'type': 'topic', 'text': 'Номинация: %s → %s' % (old['topics'].get(o.get('topic_id'), ('', '?'))[1], base['nom'])})
        if str(o.get('voting_number') or '') != str(r.get('voting_number') or ''):
            ch.append({'type': 'number', 'text': 'Номер карточки: %s → %s' % (o.get('voting_number') or '—', r.get('voting_number') or '—')})
        ov, nv = old['vals'].get(rid, {}), new['vals'].get(rid, {})
        fields = []
        for k in sorted(set(ov) | set(nv), key=lambda k: (str(k[0]), k[1])):
            a, b = ov.get(k, []), nv.get(k, [])
            if sorted(a) == sorted(b):
                continue
            ftype, section = new['types'].get((rid,) + k) or old['types'].get((rid,) + k) or ('', '')
            title = k[1] or section or 'поле'
            if ftype in ('file', 'image'):
                if not a:
                    fields.append({'type': 'file', 'text': '«%s»: загружен файл %s' % (title, ', '.join(_file_name(x) for x in b))})
                elif not b:
                    fields.append({'type': 'file', 'text': '«%s»: файл удалён' % title})
                else:
                    fields.append({'type': 'file', 'text': '«%s»: файл заменён → %s' % (title, ', '.join(_file_name(x) for x in b))})
            elif not a:
                fields.append({'type': 'field', 'text': '«%s»: заполнено «%s»' % (title, _short('; '.join(b)))})
            elif not b:
                fields.append({'type': 'field', 'text': '«%s»: очищено (было «%s»)' % (title, _short('; '.join(a)))})
            else:
                fields.append({'type': 'field', 'text': '«%s»: «%s» → «%s»' % (title, _short('; '.join(a), 50), _short('; '.join(b), 50))})
        files = [f for f in fields if f['type'] == 'file']
        other = [f for f in fields if f['type'] != 'file']
        ch += files + other[:MAX_FIELDS]
        if len(other) > MAX_FIELDS:
            ch.append({'type': 'field', 'text': 'и ещё %d полей' % (len(other) - MAX_FIELDS)})
        if ch:
            items.append(dict(base, kind='changed', changes=ch))
    for rid, o in old['reqs'].items():
        if rid not in new['reqs']:
            items.append({'id': rid, 'code': _label(o, old['topics']), 'title': o.get('voting_title') or '',
                          'nom': old['topics'].get(o.get('topic_id'), ('', ''))[1], 'status': o.get('status'),
                          'status_label': status_label(o.get('status')), 'update_time': o.get('update_time') or '',
                          'kind': 'removed', 'changes': [{'type': 'removed', 'text': 'Заявка удалена с сайта'}]})
    items.sort(key=lambda x: x['update_time'], reverse=True)
    counts = defaultdict(int)
    for it in items:
        for t in {c['type'] for c in it['changes']}:
            counts[t] += 1
    value = {'items': items, 'counts': dict(counts), 'base_synced': old['synced'], 'synced': new['synced']}
    _CACHE.update(key=key, value=value)
    return value


def bases(folder):
    """Версии базы, с которыми можно сравнить: отметка «Просмотрено» и резервные копии (новые сверху)."""
    out = []
    seen = os.path.join(folder, SEEN)
    if os.path.isfile(seen):
        out.append({'id': 'seen', 'path': seen, 'label': 'с отметки «Просмотрено» — %s' % _stamp(seen)})
    bdir = os.path.join(folder, 'backups')
    if os.path.isdir(bdir):
        for f in sorted((f for f in os.listdir(bdir) if f.endswith('.db')), reverse=True):
            p = os.path.join(bdir, f)
            out.append({'id': 'backup:' + f, 'path': p, 'label': 'с обновления %s' % _stamp(p)})
    return out


def _stamp(path):
    return time.strftime('%d.%m %H:%M', time.localtime(os.path.getmtime(path)))


def mark_seen(folder, db_path):
    tmp = os.path.join(folder, SEEN + '.tmp')
    shutil.copy2(db_path, tmp)
    os.replace(tmp, os.path.join(folder, SEEN))
    os.utime(os.path.join(folder, SEEN))  # время отметки, а не время загрузки базы

