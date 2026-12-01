"""Печатные выгрузки по расписанию: бланки жюри, программы для служб, смотр костюма, конструктор."""

import io
import json
import re
from collections import OrderedDict

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.pagebreak import Break

# Хорошо различимые цвета номинаций (набор «20 distinct colors» С. Трубецкого), с цветом текста поверх
PALETTE = [('E6194B', 'FFFFFF'), ('3CB44B', 'FFFFFF'), ('FFE119', '000000'), ('4363D8', 'FFFFFF'), ('F58231', '000000'),
           ('911EB4', 'FFFFFF'), ('42D4F4', '000000'), ('F032E6', 'FFFFFF'), ('BFEF45', '000000'), ('FABED4', '000000'),
           ('469990', 'FFFFFF'), ('DCBEFF', '000000'), ('9A6324', 'FFFFFF'), ('FFFAC8', '000000'), ('800000', 'FFFFFF'),
           ('AAFFC3', '000000'), ('808000', 'FFFFFF'), ('FFD8B1', '000000'), ('000075', 'FFFFFF'), ('A9A9A9', '000000')]

# Источники колонок: id → (подпись, описание, ширина по умолчанию)
SOURCES = OrderedDict([
    ('seq', ('№', 'сквозной номер по расписанию: 001, 002…', 'num')),
    ('time', ('Время', 'время по расписанию', 'short')),
    ('code', ('Код', 'код и номер в номинации, напр. «scn 14»', 'short')),
    ('title', ('Название по программе', 'строка из расписания', 'wide')),
    ('voting_title', ('Название заявки', 'название на сайте', 'wide')),
    ('nom', ('Номинация', '', 'mid')),
    ('character', ('Персонаж', 'персонаж и откуда', 'mid')),
    ('nick', ('Ник', 'ники участников', 'mid')),
    ('exit', ('Выход', 'с точки / из-за кулис', 'short')),
    ('duration', ('Длит.', 'продолжительность, мин:сек', 'short')),
    ('prep', ('Подготовка сцены', 'нужно ли время на подготовку сцены', 'short')),
    ('help', ('Требуемая помощь', 'задачи технических помощников', 'wide')),
    ('helpers', ('Помощников', 'сколько технических помощников', 'short')),
    ('props', ('Реквизит', 'декорации, реквизит, информация о выходе', 'wide')),
    ('light', ('Свет', 'световой сценарий / пожелания; 📎 — сценарий отдельным файлом', 'wide')),
    ('track', ('Трек', 'исполнитель — название трека', 'mid')),
    ('description', ('Описание', 'описание выступления', 'wide')),
    ('review', ('Зачем смотр', 'почему хотят пройти смотр костюма', 'wide')),
    ('note', ('Заметка', 'локальная заметка организатора по заявке', 'wide')),
    ('blank_short', ('Оценка', 'пустое короткое поле для записи', 'short')),
    ('blank_long', ('Комментарий', 'пустое длинное поле для записи', 'blank')),
    ('check', ('✓', 'пустая клетка для отметки', 'tick')),
])

WIDTHS = {'num': 5.5, 'tick': 4, 'short': 9, 'mid': 22, 'wide': 42, 'blank': 46}

BUILTIN = [
    {'id': 'jury', 'name': 'Бланки жюри', 'orientation': 'portrait', 'headers': 'noms', 'color': True, 'page_per_nom': False,
     'row_height': 'tall', 'columns': [{'src': 'seq'}, {'src': 'title'}, {'src': 'blank_short', 'title': 'Оценка'},
                                       {'src': 'blank_long', 'title': 'Комментарий'}],
     'desc': 'Цвет ячейки с номером — номинация, расшифровка цветов печатается в начале.'},
    {'id': 'volunteer', 'name': 'Программа волонтёра сцены', 'orientation': 'landscape', 'headers': 'all', 'color': False,
     'columns': [{'src': 'seq'}, {'src': 'title'}, {'src': 'help'}, {'src': 'props'}]},
    {'id': 'sound', 'name': 'Программа звукорежиссёра', 'orientation': 'landscape', 'headers': 'all', 'color': False,
     'columns': [{'src': 'seq'}, {'src': 'title'}, {'src': 'exit'}, {'src': 'duration'}, {'src': 'prep'}]},
    {'id': 'print', 'name': 'Программа для печати', 'orientation': 'portrait', 'headers': 'all', 'color': False,
     'columns': [{'src': 'seq'}, {'src': 'title'}]},
    {'id': 'light', 'name': 'Программа светорежиссёра', 'orientation': 'landscape', 'headers': 'all', 'color': False,
     'columns': [{'src': 'seq'}, {'src': 'title'}, {'src': 'light'}]},
    {'id': 'host', 'name': 'Программа ведущего', 'orientation': 'portrait', 'headers': 'all', 'color': False,
     'columns': [{'src': 'seq'}, {'src': 'title'}, {'src': 'prep'}]},
    {'id': 'review', 'name': 'Смотр костюма', 'orientation': 'landscape', 'headers': 'noms', 'color': False, 'only_review': True,
     'row_height': 'tall',
     'columns': [{'src': 'seq'}, {'src': 'title'}, {'src': 'review'}, {'src': 'blank_short', 'title': 'Оценка'},
                 {'src': 'blank_long', 'title': 'Комментарий'}],
     'desc': 'Только заявки с отметкой «Хочу пройти смотр костюма».'},
]


def _has(title, *words):
    t = (title or '').lower()
    return any(w in t for w in words)


def _fmt_minutes(v):
    try:
        m = float(str(v).replace(',', '.'))
    except ValueError:
        return str(v)
    sec = int(round(m * 60))
    return '%d:%02d' % divmod(sec, 60)


def _yes(v):
    return str(v).strip().lower() in ('yes', 'да', 'true', '1', 'on')


class RequestFields:
    """Значения анкеты одной заявки с удобным поиском по словам в названии поля."""

    def __init__(self, values):
        self.values = values

    def find(self, *words, types=None, exclude=()):
        out = []
        for v in self.values:
            if not v['value'] or not _has(v['title'], *words) or _has(v['title'], *exclude):
                continue
            if types and v['type'] not in types:
                continue
            if v['type'] in ('file', 'image'):
                continue
            if v['value'] not in out:
                out.append(v['value'])
        return out

    def has_file(self, *words):
        return any(v['type'] in ('file', 'image') and v['value'] and _has(v['title'], *words) for v in self.values)

    def exact(self, title):
        return [v['value'] for v in self.values if v['title'] == title and v['value'] and v['type'] not in ('file', 'image')]


def cell(src, row, req, fields, notes=None):
    j = '\n'.join
    if src == 'seq':
        return row.get('seq', '')
    if src == 'time':
        return row.get('time', '')
    if src == 'code':
        return ('%s %s' % (row.get('code', ''), row.get('num', ''))).strip()
    if src == 'title':
        return row.get('title', '')
    if src == 'nom':
        return row.get('nom', '')
    if src == 'note':
        rid = row.get('request_id')
        return (notes or {}).get(rid, '') or (notes or {}).get(str(rid), '') if rid is not None else ''
    if src.startswith('blank') or src == 'check':
        return ''
    if not req:
        return ''
    if src == 'voting_title':
        return req['voting_title'] or ''
    if src == 'character':
        ch, fr = fields.find('персонаж', exclude=('изображение',)), fields.find('откуда персонаж')
        ch = [c for c in ch if c not in fr]
        return '; '.join(ch) + (' (' + '; '.join(fr) + ')' if fr else '')
    if src == 'nick':
        return '; '.join(fields.find('ник', 'отображаемое всем имя'))
    if src == 'exit':
        vals = fields.find('начало выступления', 'выход на сцену', exclude=('информация',))
        return '; '.join({'с точки на сцене': 'С точки', 'из-за кулис': 'Кулисы'}.get(v.lower(), v) for v in vals)
    if src == 'duration':
        vals = fields.find('продолжительность')
        return _fmt_minutes(vals[0]) if vals else ''
    if src == 'prep':
        return '; '.join(fields.find('подготовки сцены', 'подготовка сцены'))
    if src == 'help':
        return j(fields.find('задачи помощника'))
    if src == 'helpers':
        n = len({v['request_section_id'] for v in fields.values if _has(v['section_title'], 'помощник') and v['value']})
        return n or ''
    if src == 'props':
        return j(fields.find('реквизит', 'информация о выходе', 'декорац'))
    if src == 'light':
        text = j(fields.find('световой сценарий', 'свет', exclude=('согласие',)))
        if fields.has_file('свет'):
            text = ('📎 Сценарий файлом' + ('\n' + text if text else ''))
        return text
    if src == 'track':
        return ' — '.join(x for x in ('; '.join(fields.find('исполнитель')), '; '.join(fields.find('название трека', 'название песни', 'автор и название'))) if x)
    if src == 'description':
        return j(fields.find('описание выступления'))
    if src == 'review':
        return j(fields.find('почему вы хотите пройти смотр', 'смотр', exclude=('хочу пройти',)))
    if src.startswith('f:'):
        return j(fields.exact(src[2:]))
    return ''


def column_title(col):
    if col.get('title'):
        return col['title']
    if col['src'].startswith('f:'):
        return col['src'][2:]
    return SOURCES.get(col['src'], (col['src'],))[0]


def column_width(col):
    if col['src'].startswith('f:'):
        return 'wide'
    return col.get('width') or SOURCES.get(col['src'], ('', '', 'mid'))[2]


def build(store, plan, tpl, days=None, topic_ids=None):
    """Строки для печати. tpl — шаблон (см. BUILTIN). Возвращает {title, columns, rows, legend}."""
    rows = plan['rows']
    ids = [r['request_id'] for r in rows if r['kind'] == 'item' and r.get('request_id')]
    reqs = {r['id']: r for r in store.requests()}
    vals = store.values_by_request(ids)
    days = set(days or [])
    topic_ids = set(topic_ids or [])
    noms = OrderedDict()
    for r in rows:
        if r['kind'] == 'item':
            noms.setdefault(r.get('topic_id') or r['code'], r.get('nom') or r['code'])
    colors = {k: PALETTE[i % len(PALETTE)] for i, k in enumerate(noms)}
    color_col = next((i for i, c in enumerate(tpl['columns']) if c['src'] == 'seq'), 0)

    cols = [{'title': column_title(c), 'width': column_width(c), 'src': c['src']} for c in tpl['columns']]
    out = []
    pending = []  # заголовки ждут первого номера, чтобы не печатать пустые блоки
    headers = tpl.get('headers', 'all')  # all | noms | none
    for r in rows:
        if days and r.get('day') not in days:
            continue
        if r['kind'] != 'item':
            if headers == 'none' or (headers == 'noms' and r['kind'] != 'header'):
                continue
            if r['kind'] == 'header' and not r.get('topic_id') and headers == 'noms':
                continue
            entry = {'type': r['kind'], 'text': r['title'], 'time': r['time'], 'topic_id': r.get('topic_id')}
            if r['kind'] == 'header':  # заголовок номинации без единого номера не печатаем
                pending = [p for p in pending if p['type'] != 'header']
            pending.append(entry)  # выводим перед ближайшим номером, сохраняя порядок
            continue
        if r.get('withdrawn'):
            continue
        key = r.get('topic_id') or r['code']
        if topic_ids and r.get('topic_id') not in topic_ids:
            continue
        req = reqs.get(r.get('request_id'))
        fields = RequestFields(vals.get(r.get('request_id'), []))
        if tpl.get('only_review') and not any(_yes(v) for v in fields.find('хочу пройти смотр')):
            continue
        out.extend(pending)
        pending = []
        color = colors.get(key) if tpl.get('color') else None
        notes = getattr(store, 'notes', None) or {}
        out.append({'type': 'item', 'cells': [cell(c['src'], r, req, fields, notes) for c in cols],
                    'color': color[0] if color else None, 'ink': color[1] if color else None, 'color_col': color_col,
                    'nom': r.get('nom'), 'topic': str(key),
                    'request_id': r.get('request_id'), 'missing': not req})
    codes = {r.get('topic_id') or r['code']: r['code'] for r in rows if r['kind'] == 'item'}
    legend = [{'title': t, 'code': codes.get(k, ''), 'color': colors[k][0], 'ink': colors[k][1],
               'n': sum(1 for o in out if o.get('topic') == str(k))}
              for k, t in noms.items() if tpl.get('color') and any(o.get('topic') == str(k) for o in out)]
    return {'title': tpl.get('name', 'Выгрузка'), 'columns': cols, 'rows': out, 'legend': legend,
            'orientation': tpl.get('orientation', 'portrait'), 'page_per_nom': bool(tpl.get('page_per_nom')),
            'row_height': tpl.get('row_height', 'normal'), 'count': sum(1 for o in out if o['type'] == 'item')}


def to_xlsx(doc, event_title=''):
    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r'[\[\]\*\?/\\:]', ' ', doc['title'])[:31]
    thin = Side(style='thin', color='999999')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ncol = len(doc['columns'])
    ws.append([((event_title + ' — ') if event_title else '') + doc['title']])
    ws['A1'].font = Font(bold=True, size=14)
    if doc['legend']:
        ws.append(['Цвет номера = номинация:'])
        ws.cell(ws.max_row, 1).font = Font(bold=True)
        for l in doc['legend']:
            ws.append(['', '%s — %s (%d)' % (l['code'], l['title'], l['n'])])
            c = ws.cell(ws.max_row, 1)
            c.fill = PatternFill('solid', fgColor=l['color'])
            c.border = border
        ws.append([])
    head_row = ws.max_row + 1
    ws.append([c['title'] for c in doc['columns']])
    for c in ws[head_row]:
        c.font = Font(bold=True)
        c.fill = PatternFill('solid', fgColor='E8EEF7')
        c.border = border
        c.alignment = Alignment(vertical='center', wrap_text=True)
    for i, c in enumerate(doc['columns'], 1):
        ws.column_dimensions[get_column_letter(i)].width = WIDTHS.get(c['width'], 20)
    tall = doc.get('row_height') == 'tall'
    first_header = True
    for r in doc['rows']:
        if r['type'] == 'item':
            ws.append([v if v != '' else None for v in r['cells']])
            for c in ws[ws.max_row]:
                c.border = border
                c.alignment = Alignment(vertical='top', wrap_text=True)
            if r.get('color'):
                c = ws.cell(ws.max_row, r['color_col'] + 1)
                c.fill = PatternFill('solid', fgColor=r['color'])
                c.font = Font(bold=True, color=r['ink'])
            if tall:
                ws.row_dimensions[ws.max_row].height = 42
        else:
            if doc.get('page_per_nom') and r['type'] == 'header' and not first_header:
                ws.row_breaks.append(Break(id=ws.max_row))
            if r['type'] == 'header':
                first_header = False
            ws.append([('%s  %s' % (r['time'], r['text'])).strip()])
            ws.merge_cells(start_row=ws.max_row, start_column=1, end_row=ws.max_row, end_column=ncol)
            c = ws.cell(ws.max_row, 1)
            c.font = Font(bold=True, size=12 if r['type'] in ('day', 'block') else 11, italic=r['type'] == 'break')
            c.fill = PatternFill('solid', fgColor='D0D7E2' if r['type'] in ('day', 'block') else 'F0F2F5')
    ws.print_title_rows = '%d:%d' % (head_row, head_row)
    ws.page_setup.orientation = doc.get('orientation', 'portrait')
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.freeze_panes = 'A%d' % (head_row + 1)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def field_catalog(store):
    """Поля анкет сценических номинаций для конструктора."""
    rows = store.db.execute('''SELECT v.title, COUNT(DISTINCT r.id) n FROM [values] v
        JOIN requests r ON r.id = v.request_id JOIN list l ON l.id = r.topic_id
        WHERE CAST(l.default_duration AS REAL) > 0 AND IFNULL(v.type, '') NOT IN ('file', 'image', 'checkbox', 'user')
        GROUP BY v.title ORDER BY n DESC''').fetchall()
    return [{'title': r[0], 'n': r[1]} for r in rows]


def normalize_template(t):
    """Проверка шаблона из интерфейса."""
    cols = [c for c in t.get('columns', []) if isinstance(c, dict) and (c.get('src') in SOURCES or str(c.get('src', '')).startswith('f:'))]
    if not cols:
        raise ValueError('В шаблоне нет ни одной колонки')
    return {
        'id': str(t.get('id') or ''), 'name': str(t.get('name') or 'Своя выгрузка')[:80],
        'orientation': 'landscape' if t.get('orientation') == 'landscape' else 'portrait',
        'headers': t.get('headers') if t.get('headers') in ('all', 'noms', 'none') else 'all',
        'color': bool(t.get('color')), 'page_per_nom': bool(t.get('page_per_nom')), 'only_review': bool(t.get('only_review')),
        'row_height': 'tall' if t.get('row_height') == 'tall' else 'normal',
        'columns': [{'src': c['src'], 'title': str(c.get('title') or '')[:60], 'width': c.get('width') if c.get('width') in WIDTHS else None}
                    for c in cols],
    }


def dumps(o):
    return json.dumps(o, ensure_ascii=False)
