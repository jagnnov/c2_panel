"""Проверка фонограмм: длительность скачанных треков, сверка с анкетой и лимитом номинации, плейлист."""

import json
import os
import re
import shutil
import subprocess

import db as dbm
import media

AUDIO = media.AUDIO_EXT
VIDEO = media.VIDEO_EXT
# ссылка (облако, YouTube) считается треком, если так названо поле: заранее её расширение неизвестно
TRACK_FIELD = re.compile(r'фонограм|трек|музык|аудио|минус|звук|видео|ролик|футаж', re.I)
# не для сцены: репетиции, оригиналы песен, примеры — их не проверяем и в плейлист не берём
SKIP_FIELD = re.compile(r'репетиц|оригинал|пример|референс', re.I)
MAIN_FIELD = re.compile(r'фонограм|минус|трек', re.I)  # главный трек ищем сначала в таких полях
LIMIT_GRACE = 5  # секунд сверх лимита номинации ещё не считаем нарушением
PLAYLIST = 'Плейлист программы.m3u8'

_DUR = {}
_PROBE = {}
LOSSLESS_EXT = {'.wav', '.flac', '.aiff', '.aif', '.alac'}


def has_reader():
    try:
        import mutagen  # noqa: F401
        return True
    except ImportError:
        return bool(shutil.which('ffprobe'))


def _probe_ffprobe(path):
    if not shutil.which('ffprobe'):
        return None
    try:
        out = subprocess.run(
            ['ffprobe', '-v', 'error',
             '-show_entries', 'format=duration,bit_rate:stream=codec_type,codec_name,sample_rate,channels,bit_rate',
             '-of', 'json', path],
            capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        ).stdout
        return json.loads(out) if out and out.strip() else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def probe(path):
    """Технические параметры трека (длительность, битрейт, частота, каналы, дорожки)."""
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    if key in _PROBE:
        return dict(_PROBE[key])
    ext = os.path.splitext(path)[1].lower()
    res = {'dur': None, 'bitrate': None, 'sample_rate': None, 'channels': None,
           'has_audio': None, 'vcodec': '', 'acodec': ''}
    try:
        import mutagen
        f = mutagen.File(path)
        info = getattr(f, 'info', None) if f is not None else None
        if info is not None:
            if getattr(info, 'length', None):
                res['dur'] = float(info.length)
            if getattr(info, 'bitrate', None):
                br = int(round(float(info.bitrate) / 1000))
                if br > 0:
                    res['bitrate'] = br
            if getattr(info, 'sample_rate', None):
                res['sample_rate'] = int(info.sample_rate)
            if getattr(info, 'channels', None):
                res['channels'] = int(info.channels)
            if ext in AUDIO and res['dur'] is not None:
                res['has_audio'] = True
    except Exception:  # noqa: BLE001 — битый или неизвестный формат
        pass

    need_ff = res['dur'] is None or ext in VIDEO or (res['sample_rate'] is None and res['channels'] is None)
    if need_ff:
        data = _probe_ffprobe(path)
        if isinstance(data, dict):
            fmt_info = data.get('format') or {}
            streams = data.get('streams') or []
            if res['dur'] is None and fmt_info.get('duration'):
                try:
                    res['dur'] = float(fmt_info['duration'])
                except ValueError:
                    pass
            audio_s = next((s for s in streams if s.get('codec_type') == 'audio'), None)
            video_s = next((s for s in streams if s.get('codec_type') == 'video'), None)
            if streams:
                res['has_audio'] = bool(audio_s)
            if video_s:
                res['vcodec'] = video_s.get('codec_name') or ''
            if audio_s:
                res['acodec'] = audio_s.get('codec_name') or ''
                if res['sample_rate'] is None and audio_s.get('sample_rate'):
                    try:
                        res['sample_rate'] = int(audio_s['sample_rate'])
                    except ValueError:
                        pass
                if res['channels'] is None and audio_s.get('channels'):
                    try:
                        res['channels'] = int(audio_s['channels'])
                    except ValueError:
                        pass
                br_raw = audio_s.get('bit_rate') or (fmt_info.get('bit_rate') if not video_s else None)
                if res['bitrate'] is None and br_raw:
                    try:
                        br = int(round(float(br_raw) / 1000))
                        if br > 0:
                            res['bitrate'] = br
                    except ValueError:
                        pass

    _PROBE[key] = dict(res)
    _DUR[key] = res['dur']
    return res


def duration(path):
    """Длительность в секундах (mutagen, иначе ffprobe, если установлен) или None."""
    return probe(path)['dur']


def fmt_tech(info, kind='audio'):
    """Короткая строка техпараметров для таблицы треков."""
    parts = []
    if info.get('bitrate'):
        parts.append('%d кбит/с' % info['bitrate'])
    if info.get('sample_rate'):
        sr = info['sample_rate']
        parts.append(('%.1f кГц' % (sr / 1000.0)).replace('.0 ', ' ') if sr >= 1000 else '%d Гц' % sr)
    ch = info.get('channels')
    if ch == 1:
        parts.append('моно')
    elif ch == 2:
        parts.append('стерео')
    elif ch and ch > 2:
        parts.append('%d кан.' % ch)
    if kind == 'video':
        if info.get('vcodec'):
            parts.append(info['vcodec'])
        if info.get('has_audio') is False:
            parts.append('без звука')
    return ' · '.join(parts)


def fmt(sec):
    if sec is None:
        return ''
    sec = int(round(sec))
    return '%d:%02d' % divmod(sec, 60)


def _manifest(target):
    try:
        with open(os.path.join(target, media.MANIFEST), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _order(r):
    seq = str(r.get('seq') or '')
    return (0, int(seq)) if seq.isdigit() else (1, 0)


def report(store, client, target, statuses=('approved',), tolerance=15):
    """Сценические заявки в порядке программы, у каждой — треки, длительности и замечания."""
    reqs = [r for r in store.requests(None, statuses) if dbm.is_scene(r)]
    reqs.sort(key=_order)  # sort устойчивый: без сквозного номера — в порядке номинаций, в конце
    vals = store.values_by_request([r['id'] for r in reqs])
    files = {}
    for it in media.collect_files(store, client, None, statuses):
        files.setdefault(it['request_id'], []).append(it)
    manifest = _manifest(target)
    rows, total = [], 0.0
    for r in reqs:
        tracks = []
        for it in files.get(r['id'], []):
            if SKIP_FIELD.search(it['field']):
                continue
            prev = manifest.get(it['key'])
            ext = it['ext'] if it['kind'] != 'link' else os.path.splitext(prev['rel'])[1].lower() if prev else ''
            if not (ext in AUDIO or ext in VIDEO or (it['kind'] == 'link' and TRACK_FIELD.search(it['field']))):
                continue
            path = os.path.join(target, *prev['rel'].split('/')) if prev else None
            t = {'field': it['field'], 'key': it['key'], 'url': it['url'], 'ext': ext,
                 'kind': 'audio' if ext in AUDIO else 'video' if ext in VIDEO else 'link',
                 'dur': None, 'rel': '', 'state': 'missing', 'tech': '', 'bitrate': None,
                 'sample_rate': None, 'channels': None, 'has_audio': None}
            if path and os.path.isfile(path):
                t['rel'] = prev['rel']
                t['state'] = 'outdated' if prev.get('update_time') != it['update_time'] else 'ok'
                info = probe(path)
                t['dur'] = info['dur']
                t['bitrate'] = info['bitrate']
                t['sample_rate'] = info['sample_rate']
                t['channels'] = info['channels']
                t['has_audio'] = info['has_audio']
                t['tech'] = fmt_tech(info, t['kind'])
                if t['dur'] is None:
                    t['state'] = 'unreadable'
            tracks.append(t)
        # главный трек — звук из поля «Фонограмма» (иначе любой звук, иначе видео), самый длинный: по нему и сверяем
        measured = [t for t in tracks if t['dur']]
        main = None
        for pick in (lambda t: t['kind'] == 'audio' and MAIN_FIELD.search(t['field']), lambda t: t['kind'] == 'audio', lambda t: True):
            main = max((t for t in measured if pick(t)), key=lambda t: t['dur'], default=None)
            if main:
                break
        declared = dbm._duration_minutes(vals[r['id']])  # noqa: SLF001
        limit = float(r['default_duration'] or 0)
        problems = []
        if not tracks:
            problems.append({'code': 'none', 'text': 'нет фонограммы в заявке'})
        missing = [t for t in tracks if t['state'] == 'missing']
        if missing:
            problems.append({'code': 'missing', 'text': 'не скачано: %d' % len(missing) +
                             (' (ссылка)' if all(t['kind'] == 'link' for t in missing) else '')})
        if any(t['state'] == 'outdated' for t in tracks):
            problems.append({'code': 'outdated', 'text': 'заявка менялась после скачивания — перекачайте'})
        if any(t['state'] == 'unreadable' for t in tracks):
            problems.append({'code': 'unreadable', 'text': 'не удалось прочитать файл'})
        if main and limit and main['dur'] > limit * 60 + LIMIT_GRACE:
            problems.append({'code': 'limit', 'text': 'длиннее лимита номинации: %s при лимите %s' % (fmt(main['dur']), fmt(limit * 60))})
        if main and declared and abs(main['dur'] - declared * 60) > tolerance:
            problems.append({'code': 'declared', 'text': 'в анкете указано %s, а трек %s' % (fmt(declared * 60), fmt(main['dur']))})
        # технический аудит скачанных дорожек
        has_separate_audio = any(t['kind'] == 'audio' for t in tracks)
        low_br = next((t for t in measured if t['bitrate'] and t['bitrate'] < 128 and t['ext'] not in LOSSLESS_EXT), None)
        if low_br:
            problems.append({'code': 'bitrate', 'text': 'низкий битрейт: %d кбит/с' % low_br['bitrate']})
        if any(t['channels'] == 1 for t in measured if t['kind'] == 'audio' or not has_separate_audio):
            problems.append({'code': 'mono', 'text': 'моно-дорожка (1 канал)'})
        low_sr = next((t for t in measured if t['sample_rate'] and t['sample_rate'] < 44100), None)
        if low_sr:
            problems.append({'code': 'samplerate', 'text': 'низкая частота дискретизации: %d Гц' % low_sr['sample_rate']})
        if not has_separate_audio and any(t['kind'] == 'video' and t['has_audio'] is False for t in measured):
            problems.append({'code': 'no_audio', 'text': 'в видео нет звуковой дорожки'})
        if main:
            total += main['dur']
        rows.append({'id': r['id'], 'seq': r.get('seq', ''), 'time': r.get('plan_time', ''), 'code': dbm.request_code(r) or '№%s' % r['number'],
                     'title': r['voting_title'] or '', 'nom': r['nom'] or '', 'status': r['status'], 'status_label': r['status_label'],
                     'tracks': tracks, 'main': main and main['key'], 'dur': main and main['dur'], 'declared': declared and declared * 60,
                     'limit': limit * 60 or None, 'problems': problems})
    return {'rows': rows, 'total_sec': total, 'target': target, 'reader': has_reader(),
            'downloaded': bool(manifest), 'problems': sum(1 for r in rows if r['problems'])}


def table(rep):
    """Строки для Excel — по строке на трек (у заявки без треков — одна строка)."""
    out = []
    for r in rep['rows']:
        for t in (r['tracks'] or [None]):
            out.append({'Сквозной №': r['seq'], 'Время': r['time'], 'Номер': r['code'], 'Название': r['title'],
                        'Номинация': r['nom'], 'Поле': t['field'] if t else '', 'Файл': t['rel'] if t else '',
                        'Длительность': fmt(t['dur']) if t else '', 'Параметры': t.get('tech', '') if t else '',
                        'В анкете': fmt(r['declared']), 'Лимит номинации': fmt(r['limit']),
                        'Замечания': '; '.join(p['text'] for p in r['problems']), '_warn': bool(r['problems'])})
    return out


def write_playlist(rep):
    """M3U8 в папке медиа: относительные пути, порядок программы — папку можно унести целиком."""
    lines = ['#EXTM3U']
    n = 0
    for r in rep['rows']:
        tracks = sorted((t for t in r['tracks'] if t['rel']), key=lambda t: t['key'] != r['main'])
        for t in tracks:
            name = ' · '.join(x for x in (str(r['seq'] or ''), r['code'], r['title']) if x)
            if len(tracks) > 1:
                name += ' (%s)' % t['field']
            lines.append('#EXTINF:%d,%s' % (int(round(t['dur'] or -1)), name.replace('\n', ' ')))
            lines.append(t['rel'])
            n += 1
    path = os.path.join(rep['target'], PLAYLIST)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return path, n
