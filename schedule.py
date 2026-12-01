"""Конструктор расписания: то же дерево, что «Планирование расписания» на сайте
(день → место → номинации, события, перерывы, заявки), черновик на этом компьютере и выгрузка на сайт.

Время считается так же, как на сайте (planner.html, calcPlanRec): место начинается в своё время,
дальше каждый блок идёт за предыдущим. Длина заявки — её «duration» + 7 секунд, а если её нет —
длительность номинации по умолчанию. Время в мс, где «UTC» = время на часах фестиваля.
"""

import calendar
import copy
import hashlib
import json
import os
import time
import uuid

DAY_MS = 24 * 3600 * 1000
DRAFT = 'конструктор.json'
BACKUPS = 'расписание-сайта'
KEEP_BACKUPS = 30
CONTAINERS = ('day', 'place', 'topic')
STATUS_OK = 'approved'


def new_uid():
    return str(uuid.uuid4())


# ---------------------------------------------------------------- данные о заявках

class Catalog:
    """Номинации и заявки (topics/get_list + topics/get_req_for_planner) — для длины, названий и участников."""

    def __init__(self, topics, planner):
        self.topics = {t['id']: t for t in topics}
        self.requests = {r['id']: r for r in (planner or {}).get('requests', [])}
        self.members = {}
        for m in (planner or {}).get('members', []):
            self.members.setdefault(m['request_id'], []).append(m)

    def scene_topics(self):
        return [t for t in self.topics.values() if _num(t.get('default_duration'))]

    def length(self, req):
        """Минуты на сцене — как fillBlocks на сайте."""
        d = req.get('duration')
        if _is_num(d):
            return float(d) + 7 / 60
        t = self.topics.get(req.get('topic_id')) or {}
        return _num(t.get('default_duration'))

    def title(self, req):
        t = self.topics.get(req.get('topic_id')) or {}
        head = '%s %s, ' % (t.get('card_code') or '', req['voting_number']) if req.get('voting_number') else '№ %s, ' % req.get('number')
        return head + (req.get('voting_title') or req.get('user_title') or '')


def _is_num(v):
    try:
        float(v)
        return v is not None and v != ''
    except (TypeError, ValueError):
        return False


def _num(v):
    return float(v) if _is_num(v) else 0.0


def fmt_len(minutes):
    sec = int(minutes * 60)
    if sec // 60:
        return '%d мин.' % (sec // 60)
    return '%d сек.' % sec if sec else '---'


# ---------------------------------------------------------------- обход дерева

def walk(nodes, parent=None, depth=0):
    for i, n in enumerate(nodes or []):
        yield n, parent, i, depth
        yield from walk(n.get('nodes'), n, depth + 1)


def find(tree, uid):
    for n, parent, i, _ in walk(tree):
        if n.get('uid') == uid:
            return n, parent, i
    return None, None, None


def siblings(tree, parent):
    return tree if parent is None else parent.setdefault('nodes', [])


def request_ids(tree):
    return [n['request_id'] for n, *_ in walk(tree) if n.get('type') == 'request']


# ---------------------------------------------------------------- пересчёт как на сайте

def refresh(tree, cat):
    """Обновить заявки в дереве (название, статус, длина, участники) и пересчитать время и суммы."""
    for n, *_ in walk(tree):
        if not n.get('uid'):
            n['uid'] = new_uid()
        if n.get('type') == 'request':
            req = cat.requests.get(n.get('request_id'))
            if req:
                t = cat.topics.get(req.get('topic_id')) or {}
                n['title'] = cat.title(req)
                n['status'] = req.get('status')
                n['topic_id'] = req.get('topic_id')
                n['card_code'] = t.get('card_code')
                n['request_length'] = cat.length(req)
                n['request_length_text'] = fmt_len(n['request_length'])
                n['members'] = [dict(m, uid=m.get('uid') or new_uid()) for m in cat.members.get(req['id'], [])]
        elif n.get('type') == 'topic':
            t = cat.topics.get(n.get('topic_id'))
            if t and not n.get('title'):
                n['title'] = t.get('title')
    _calc(tree, None, None)
    return tree


def _zero(n):
    for k in ('sum_count', 'sum_length', 'approved_count', 'approved_length', 'other_count', 'other_length'):
        n[k] = 0


def _calc(nodes, parent, start):
    """Порт calcPlanRec с сайта: время и суммы."""
    for i, b in enumerate(nodes):
        t = b.get('type')
        if t == 'place':
            hm = int(b.get('time_start') or 12 * 3600000) % DAY_MS
            day = (int(start) // DAY_MS) * DAY_MS if start is not None else (int(b.get('time_start') or 0) // DAY_MS) * DAY_MS
            b['time_start'] = day + hm
            b['time_end'] = b['time_start']
        elif t == 'topic':
            b['time_start'] = start if i == 0 else nodes[i - 1]['time_end']
            b['time_end'] = b['time_start']
        elif t != 'day':
            b['time_start'] = start if i == 0 else nodes[i - 1]['time_end']
            b.pop('c2_late', None)
            if b.get('c2_until') is not None and t in ('event', 'break'):
                # «закончить в ЧЧ:ММ»: блок тянется до этого времени — следующий начнётся ровно тогда
                target = (b['time_start'] // DAY_MS) * DAY_MS + int(b['c2_until']) * 60000
                if target < b['time_start']:
                    b['c2_late'] = True  # программа до него уже идёт дольше
                b['request_length'] = max(0, target - b['time_start']) / 60000
            elif b.get('c2_round') and t in ('event', 'break'):
                # округление: блок растягивается, чтобы следующий начался в «круглое» время
                step = int(b['c2_round']) * 60000
                base = b['time_start'] + int(_num(b.get('c2_len', b.get('request_length'))) * 60000)
                b['request_length'] = (-(-base // step) * step - b['time_start']) / 60000
            length = _num(b.get('request_length'))
            b['time_end'] = int(b['time_start'] + length * 60000)
            if parent is not None and parent.get('time_end') is not None:
                parent['time_end'] = int(parent['time_end'] + length * 60000)
        if 'nodes' in b:
            _zero(b)
            if 'date_start' in b:
                _calc(b['nodes'], b, b['date_start'])
            else:
                _calc(b['nodes'], b, b.get('time_start'))
            if t == 'place' and b['nodes']:
                b['time_end'] = b['nodes'][-1]['time_end']
        if parent is None:
            continue
        if t == 'request':
            length = _num(b.get('request_length'))
            parent['sum_count'] = parent.get('sum_count', 0) + 1
            parent['sum_length'] = parent.get('sum_length', 0) + length
            if b.get('status') == STATUS_OK:
                parent['approved_count'] = parent.get('approved_count', 0) + 1
                parent['approved_length'] = parent.get('approved_length', 0) + length
            elif b.get('status') in ('pending', 'waiting', 'materials', 'review', 'disapproved'):
                parent['other_count'] = parent.get('other_count', 0) + 1
                parent['other_length'] = parent.get('other_length', 0) + length
        else:
            for k in ('sum_count', 'sum_length', 'approved_count', 'approved_length', 'other_count', 'other_length'):
                parent[k] = parent.get(k, 0) + (b.get(k) or 0)


def hhmm(ms):
    if ms is None:
        return ''
    m = (int(ms) % DAY_MS) // 60000
    return '%02d:%02d' % divmod(m, 60)


def ddmm(ms):
    return time.strftime('%d.%m.%Y', time.gmtime(int(ms) / 1000)) if ms else ''


# ---------------------------------------------------------------- правила, как на сайте

def can_hold(parent, node):
    """Можно ли положить node в parent (None — корень). Правила accept() из planner.html."""
    t = node.get('type')
    pt = parent.get('type') if parent else None
    if t == 'day':
        return parent is None
    if t == 'place':
        return pt == 'day'
    if t in ('topic', 'event', 'break'):
        return pt == 'place'
    if t == 'request':
        return pt == 'place' or (pt == 'topic' and parent.get('topic_id') == node.get('topic_id'))
    return False


def _contains(node, other):
    return any(n is other for n, *_ in walk(node.get('nodes')))


def move(tree, uid, parent_uid, index, cat=None):
    """Переместить блок в parent_uid (None — корень) на позицию index."""
    node, parent, i = find(tree, uid)
    if node is None:
        raise ValueError('Блок не найден — обновите страницу')
    dest = None
    if parent_uid:
        dest = find(tree, parent_uid)[0]
        if dest is None:
            raise ValueError('Место назначения не найдено')
        if dest is node or _contains(node, dest):
            raise ValueError('Нельзя переместить блок внутрь самого себя')
    if not can_hold(dest, node):
        raise ValueError(_why(node, dest))
    src = siblings(tree, parent)
    src.pop(i)
    dst = siblings(tree, dest)
    if dst is src and index > i:
        index -= 1
    dst.insert(max(0, min(index, len(dst))), node)
    _drop_empty_topic(tree, parent)
    if cat is not None:
        _wrap(tree, node, cat)
    return node


def _drop_empty_topic(tree, topic):
    """Номинация, из которой забрали последнюю заявку, исчезает сама."""
    if topic is not None and topic.get('type') == 'topic' and not topic.get('nodes'):
        _, parent, i = find(tree, topic.get('uid'))
        if parent is not None:
            siblings(tree, parent).pop(i)


def _wrap(tree, node, cat):
    """Заявка, поставленная прямо в место, получает подраздел своей номинации: присоединяется
    к соседнему блоку той же номинации, а если его нет — для неё создаётся новый блок."""
    if node.get('type') != 'request':
        return
    _, parent, i = find(tree, node['uid'])
    if parent is None or parent.get('type') != 'place':
        return
    sib = parent['nodes']
    tid = node.get('topic_id')
    prev = sib[i - 1] if i > 0 else None
    nxt = sib[i + 1] if i + 1 < len(sib) else None
    sib.pop(i)
    if prev and prev.get('type') == 'topic' and prev.get('topic_id') == tid:
        prev.setdefault('nodes', []).append(node)
    elif nxt and nxt.get('type') == 'topic' and nxt.get('topic_id') == tid:
        nxt.setdefault('nodes', []).insert(0, node)
    else:
        t = cat.topics.get(tid) or {}
        sib.insert(i, {'uid': new_uid(), 'type': 'topic', 'topic_id': tid, 'title': t.get('title') or node.get('card_code') or '',
                       'nodes': [node]})


def _why(node, dest):
    t = node.get('type')
    return {
        'day': 'День можно поставить только на верхний уровень',
        'place': 'Место можно положить только в день',
        'topic': 'Номинацию, событие и перерыв можно положить только в место',
        'event': 'Номинацию, событие и перерыв можно положить только в место',
        'break': 'Номинацию, событие и перерыв можно положить только в место',
        'request': 'Заявку можно положить в место или в блок своей номинации',
    }.get(t, 'Сюда этот блок положить нельзя')


def add(tree, kind, parent_uid, index, cat, request_id=None, topic_id=None, title=None, length=None, until=None):
    """Новый блок: day / place / event / break / topic (с её заявками, которых ещё нет в расписании) / request."""
    parent = find(tree, parent_uid)[0] if parent_uid else None
    if kind == 'day':
        node = {'uid': new_uid(), 'type': 'day', 'title': 'День %d' % (sum(1 for n in tree if n.get('type') == 'day') + 1),
                'date_start': (tree[-1]['date_start'] + DAY_MS) if tree and tree[-1].get('date_start') else 0, 'nodes': []}
    elif kind == 'place':
        node = {'uid': new_uid(), 'type': 'place', 'title': 'Место', 'time_start': 12 * 3600000, 'nodes': []}
    elif kind == 'event':
        node = {'uid': new_uid(), 'type': 'event', 'title': 'Событие', 'request_length': 10}
    elif kind == 'break':
        node = {'uid': new_uid(), 'type': 'break', 'title': 'Перерыв', 'request_length': 20}
    elif kind == 'topic':
        t = cat.topics.get(topic_id)
        if not t:
            raise ValueError('Нет такой номинации')
        have = set(request_ids(tree))
        node = {'uid': new_uid(), 'type': 'topic', 'topic_id': t['id'], 'title': t.get('title'), 'nodes': [
            {'uid': new_uid(), 'type': 'request', 'request_id': r['id']}
            for r in sorted(cat.requests.values(), key=lambda r: (r.get('voting_number') is None, _num(r.get('voting_number')), _num(r.get('number'))))
            if r.get('topic_id') == t['id'] and r['id'] not in have and r.get('status') != 'disapproved']}
    elif kind == 'request':
        req = cat.requests.get(request_id)
        if not req:
            raise ValueError('Нет такой заявки')
        if request_id in request_ids(tree):
            raise ValueError('Эта заявка уже есть в расписании')
        node = {'uid': new_uid(), 'type': 'request', 'request_id': request_id, 'topic_id': req.get('topic_id')}
    else:
        raise ValueError('Неизвестный блок')
    if title and kind in ('event', 'break', 'place', 'day'):  # свой блок: название и длительность
        node['title'] = title.strip()[:200]
    if length is not None and kind in ('event', 'break'):
        node['request_length'] = max(0.0, float(length))
    if until and kind in ('event', 'break'):
        h, m = (int(x) for x in until.split(':'))
        node['c2_len'] = _num(node.get('request_length'))
        node['c2_until'] = h * 60 + m
    if not can_hold(parent, node):
        raise ValueError(_why(node, parent))
    dst = siblings(tree, parent)
    dst.insert(max(0, min(index if index is not None and index >= 0 else len(dst), len(dst))), node)
    _wrap(tree, node, cat)
    return node


def set_round(tree, minutes, kinds=('break',)):
    """Округлить конец перерывов (и событий): следующий блок начинается во время, кратное minutes.
    minutes=0 — снять округление и вернуть заданную длительность."""
    n = 0
    for node, *_ in walk(tree):
        if node.get('type') not in kinds:
            continue
        if minutes:
            node.setdefault('c2_len', _num(node.get('request_length')))
            node['c2_round'] = int(minutes)
        elif node.get('c2_round'):
            node['request_length'] = node.pop('c2_len', node.get('request_length'))
            node.pop('c2_round', None)
        n += 1
    return n


SORTS = {'number': 'по номеру карточки', 'title': 'по алфавиту', 'length': 'по длительности, короткие первыми',
         'reverse': 'в обратном порядке'}


def sort_block(tree, uid, by, cat):
    """Упорядочить заявки внутри блока номинации."""
    node = find(tree, uid)[0]
    if node is None or node.get('type') != 'topic':
        raise ValueError('Упорядочить можно только блок номинации')
    kids = node.get('nodes') or []
    if by == 'reverse':
        kids.reverse()
        return node
    def req(n):
        return cat.requests.get(n.get('request_id')) or {}
    keys = {
        'number': lambda n: (req(n).get('voting_number') is None, _num(req(n).get('voting_number')), _num(req(n).get('number'))),
        'title': lambda n: (str(req(n).get('voting_title') or n.get('title') or '').lower()),
        'length': lambda n: _num(n.get('request_length')),
    }
    if by not in keys:
        raise ValueError('Неизвестный порядок')
    kids.sort(key=keys[by])
    return node


def remove(tree, uid):
    node, parent, i = find(tree, uid)
    if node is None:
        raise ValueError('Блок не найден')
    siblings(tree, parent).pop(i)
    _drop_empty_topic(tree, parent)
    return node


def edit(tree, uid, title=None, length=None, start=None, date=None, until=None):
    node = find(tree, uid)[0]
    if node is None:
        raise ValueError('Блок не найден')
    t = node.get('type')
    if title is not None:
        if t == 'request':
            raise ValueError('Название заявки берётся с сайта')
        if not title.strip():
            raise ValueError('Пустое название')
        node['title'] = title.strip()[:200]
    if length is not None:
        if t not in ('event', 'break'):
            raise ValueError('Длительность задаётся только у события и перерыва')
        node['request_length'] = max(0.0, float(length))
        if node.get('c2_round') or node.get('c2_until') is not None:
            node['c2_len'] = node['request_length']
    if until is not None:  # '' — снять «закончить в»
        if t not in ('event', 'break'):
            raise ValueError('Время окончания задаётся только у события и перерыва')
        if until.strip():
            h, m = (int(x) for x in until.strip().split(':'))
            if not (0 <= h < 24 and 0 <= m < 60):
                raise ValueError('Время — в виде ЧЧ:ММ')
            node.setdefault('c2_len', _num(node.get('request_length')))
            node['c2_until'] = h * 60 + m
        elif node.get('c2_until') is not None:
            node.pop('c2_until')
            if not node.get('c2_round'):
                node['request_length'] = node.pop('c2_len', node.get('request_length'))
    if start is not None:
        if t != 'place':
            raise ValueError('Время начала задаётся у места')
        h, m = (int(x) for x in start.split(':'))
        node['time_start'] = (int(node.get('time_start') or 0) // DAY_MS) * DAY_MS + (h * 60 + m) * 60000
    if date is not None:
        if t != 'day':
            raise ValueError('Дата задаётся у дня')
        d, mth, y = (int(x) for x in date.split('.'))
        node['date_start'] = _utc_ms(y, mth, d)
    return node


def _utc_ms(y, m, d):
    return calendar.timegm((y, m, d, 0, 0, 0)) * 1000


# ---------------------------------------------------------------- сравнение и проверки

def skeleton(tree):
    """Суть расписания без вычисляемых полей: что сравнивать с сайтом."""
    out = []
    for n, parent, i, depth in walk(tree):
        t = n.get('type')
        row = [depth, t, n.get('uid')]
        if t == 'request':
            row.append(n.get('request_id'))
        elif t == 'topic':
            row += [n.get('topic_id'), n.get('title')]
        elif t in ('event', 'break'):
            row += [n.get('title'), round(_num(n.get('request_length')), 4)]
        elif t == 'place':
            row += [n.get('title'), int(n.get('time_start') or 0) % DAY_MS]
        elif t == 'day':
            row += [n.get('title'), n.get('date_start')]
        out.append(row)
    return out


def digest(tree):
    return hashlib.sha1(json.dumps(skeleton(tree), ensure_ascii=False).encode()).hexdigest()


def _label(n):
    if n.get('type') == 'request':
        return n.get('title') or '№%s' % n.get('request_id')
    return '«%s»' % (n.get('title') or n.get('type'))


def diff(old, new):
    """Что изменится на сайте: перенесённые, добавленные и убранные блоки, сдвиг времени."""
    def index(tree):
        out = {}
        for n, parent, i, _ in walk(tree):
            key = ('r', n['request_id']) if n.get('type') == 'request' else ('u', n.get('uid'))
            out[key] = (n, parent.get('uid') if parent else None, i)
        return out
    a, b = index(old), index(new)
    added = [_label(b[k][0]) for k in b if k not in a]
    removed = [_label(a[k][0]) for k in a if k not in b]
    moved, retimed, renamed = [], [], []
    for k in b:
        if k not in a:
            continue
        na, nb = a[k][0], b[k][0]
        if a[k][1] != b[k][1]:
            moved.append(_label(nb) + ' → в другой блок')
        if hhmm(na.get('time_start')) != hhmm(nb.get('time_start')) and nb.get('type') in ('request', 'event', 'break', 'topic'):
            retimed.append('%s: %s → %s' % (_label(nb), hhmm(na.get('time_start')), hhmm(nb.get('time_start'))))
        if nb.get('type') != 'request' and (na.get('title') != nb.get('title') or _num(na.get('request_length')) != _num(nb.get('request_length'))):
            renamed.append(_label(nb))
    order_a = [x for x in request_ids(old) if x in set(request_ids(new))]
    order_b = [x for x in request_ids(new) if x in set(request_ids(old))]
    reordered = sum(1 for x, y in zip(order_a, order_b) if x != y)
    ends = [{'title': n.get('title'), 'day': p.get('title') if p else '', 'start': hhmm(n.get('time_start')), 'end': hhmm(n.get('time_end'))}
            for n, p, *_ in walk(new) if n.get('type') == 'place']
    return {'added': added, 'removed': removed, 'moved': moved, 'retimed': retimed, 'changed': renamed,
            'reordered': reordered, 'places': ends, 'same': skeleton(old) == skeleton(new)}


def fmt_gap(minutes):
    """Как на сайте: «3 ч. 25 мин.» / «12 мин.»."""
    m = int(round(abs(minutes)))
    return ('%d ч. %d мин.' % divmod(m, 60)) if m >= 60 else '%d мин.' % m


def intersections(tree, performers):
    """Для каждой заявки — ближайший другой выход тех же выступающих (по началу номеров, как на сайте).
    {uid: {'gap': минуты, 'with': [(имя, название другого номера, минуты)]}}"""
    nodes = [n for n, *_ in walk(tree) if n.get('type') == 'request']
    by_person = {}
    for n in nodes:
        for key, name in (performers.get(n.get('request_id')) or {}).items():
            by_person.setdefault(key, []).append((name, n))
    out = {}
    for items in by_person.values():
        for name, n in items:
            for _, m in items:
                if m is n:
                    continue
                gap = ((m.get('time_start') or 0) - (n.get('time_start') or 0)) / 60000
                rec = out.setdefault(n['uid'], {'gap': None, 'with': []})
                rec['with'].append((name, m.get('title') or '', gap))
                if rec['gap'] is None or abs(gap) < abs(rec['gap']):
                    rec['gap'] = gap
    for rec in out.values():
        rec['with'].sort(key=lambda x: abs(x[2]))
    return out


def checks(tree, cat, min_gap=30, performers=None):
    """Что выглядит неправильно — показываем предупреждением перед выгрузкой (можно продолжить)."""
    warn = []
    ids = request_ids(tree)
    dup = sorted({x for x in ids if ids.count(x) > 1})
    if dup:
        warn.append({'kind': 'dup', 'title': 'Заявка стоит в расписании дважды', 'items': [cat.title(cat.requests[x]) if x in cat.requests else str(x) for x in dup]})
    bad = [n for n, *_ in walk(tree) if n.get('type') == 'request' and n.get('status') != STATUS_OK]
    if bad:
        warn.append({'kind': 'status', 'title': 'В расписании заявки, которые не приняты', 'items': ['%s (%s)' % (n.get('title'), n.get('status')) for n in bad]})
    have = set(ids)
    miss = [r for r in cat.requests.values() if r.get('status') == STATUS_OK and r['id'] not in have
            and _num((cat.topics.get(r.get('topic_id')) or {}).get('default_duration'))]
    if miss:
        warn.append({'kind': 'missing', 'title': 'Принятые сценические заявки, которых нет в расписании', 'items': [cat.title(r) for r in miss]})
    gone = [n for n, *_ in walk(tree) if n.get('type') == 'request' and n.get('request_id') not in cat.requests]
    if gone:
        warn.append({'kind': 'gone', 'title': 'Заявки, которых больше нет на сайте', 'items': [_label(n) for n in gone]})
    late = [n for n, *_ in walk(tree) if n.get('c2_late')]
    if late:
        warn.append({'kind': 'late', 'title': 'Блоки «закончить в …», до которых программа не успевает',
                     'items': ['%s: должен закончиться в %s, а начинается только в %s' % (_label(n), '%02d:%02d' % divmod(int(n['c2_until']), 60),
                                                                                          hhmm(n.get('time_start'))) for n in late]})
    empty = [n for n, *_ in walk(tree) if n.get('type') in ('place', 'topic') and not n.get('nodes')]
    if empty:
        warn.append({'kind': 'empty', 'title': 'Пустые места и номинации', 'items': [_label(n) for n in empty]})
    # выступающий (без помощников) в номерах, между выходами которых меньше min_gap минут
    if performers is not None:
        close, seen = [], set()
        uid_title = {n['uid']: n.get('title') for n, *_ in walk(tree) if n.get('type') == 'request'}
        for uid, rec in intersections(tree, performers).items():
            for name, other, gap in rec['with']:
                pair = (name, frozenset((uid_title.get(uid), other)))
                if abs(gap) < min_gap and pair not in seen:
                    seen.add(pair)
                    close.append('%s: %s и %s — между выходами %s' % (name, uid_title.get(uid), other, fmt_gap(gap)))
        if close:
            warn.append({'kind': 'close', 'title': 'Выступающий в номерах, между выходами которых меньше %d минут' % min_gap, 'items': close})
    return warn


# ---------------------------------------------------------------- черновик и резервные копии

def draft_path(folder):
    return os.path.join(folder, DRAFT)


def load_draft(folder):
    try:
        with open(draft_path(folder), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_draft(folder, draft):
    tmp = draft_path(folder) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(draft, f, ensure_ascii=False)
    os.replace(tmp, draft_path(folder))


def new_draft(tree):
    return {'tree': tree, 'base': copy.deepcopy(tree), 'base_digest': digest(tree),
            'loaded_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'dirty': False, 'history': []}


def backup(folder, tree, why):
    d = os.path.join(folder, BACKUPS)
    os.makedirs(d, exist_ok=True)
    name = '%s %s.json' % (time.strftime('%Y-%m-%d_%H-%M-%S'), why)
    k = 2
    while os.path.exists(os.path.join(d, name)):  # две записи в одну секунду — не затираем копию
        name = '%s %s (%d).json' % (time.strftime('%Y-%m-%d_%H-%M-%S'), why, k)
        k += 1
    with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
        json.dump(tree, f, ensure_ascii=False)
    files = sorted(f for f in os.listdir(d) if f.endswith('.json'))
    for f in files[:-KEEP_BACKUPS]:
        os.remove(os.path.join(d, f))
    return name


def backups(folder):
    d = os.path.join(folder, BACKUPS)
    if not os.path.isdir(d):
        return []
    return sorted((f for f in os.listdir(d) if f.endswith('.json')), reverse=True)


def read_backup(folder, name):
    if os.path.basename(name) != name or not name.endswith('.json'):
        raise ValueError('Нет такой копии')
    with open(os.path.join(folder, BACKUPS, name), encoding='utf-8') as f:
        return json.load(f)
