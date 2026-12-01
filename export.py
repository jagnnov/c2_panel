"""Выгрузка таблиц в CSV / Excel."""

import csv
import io
import re
from collections import OrderedDict

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter


WARN_FILL = PatternFill('solid', fgColor='FFF2A8')


def columns(rows):
    """Колонки без служебных (начинаются с «_»)."""
    return list(OrderedDict.fromkeys(k for r in rows for k in r.keys() if not k.startswith('_')))


def to_csv(rows):
    buf = io.StringIO()
    cols = columns(rows)
    # «;» и BOM — чтобы русский Excel открыл файл двойным кликом без мусора
    w = csv.writer(buf, delimiter=';')
    w.writerow(cols)
    for r in rows:
        w.writerow([r.get(c, '') for c in cols])
    return buf.getvalue().encode('utf-8-sig')


def _sheet_name(name, used):
    name = re.sub(r'[\[\]\*\?/\\:]', ' ', str(name or 'Без названия')).strip()[:31] or 'Лист'
    base, i = name, 2
    while name in used:
        suffix = ' (%d)' % i
        name = base[:31 - len(suffix)] + suffix
        i += 1
    used.add(name)
    return name


def _fill_sheet(ws, rows):
    cols = columns(rows)
    ws.append(cols)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill('solid', fgColor='E8EEF7')
    for r in rows:
        ws.append([r.get(c, '') for c in cols])
        for cell in ws[ws.max_row]:  # ссылки — кликабельные
            if isinstance(cell.value, str) and re.match(r'https?://', cell.value):
                cell.hyperlink = cell.value
                cell.font = Font(color='1F5FA8', underline='single')
        if r.get('_warn'):
            for cell in ws[ws.max_row]:
                cell.fill = WARN_FILL
    for i, c in enumerate(cols, 1):
        width = max([len(str(c))] + [len(str(r.get(c, ''))) for r in rows[:500]])
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 6), 60)
    ws.freeze_panes = 'A2'
    if rows:
        ws.auto_filter.ref = ws.dimensions


def to_xlsx(rows, title='Список', group_by=None):
    """group_by — имя колонки: каждая группа на своём листе (плюс общий лист «Все»)."""
    wb = Workbook()
    used = set()
    ws = wb.active
    ws.title = _sheet_name('Все' if group_by else title, used)
    _fill_sheet(ws, rows)
    if group_by:
        groups = OrderedDict()
        for r in rows:
            groups.setdefault(r.get(group_by) or 'Без группы', []).append(r)
        for g, items in groups.items():
            _fill_sheet(wb.create_sheet(_sheet_name(g, used)), items)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
