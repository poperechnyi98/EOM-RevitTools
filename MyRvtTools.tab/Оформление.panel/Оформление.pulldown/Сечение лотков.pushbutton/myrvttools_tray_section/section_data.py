# -*- coding: utf-8 -*-
"""Recognize the workbook template and validate the selected cable schedule."""
import math
import re
from collections import namedtuple

from .workbook import CellError


Cable = namedtuple('Cable', 'diameter cores section group_name')
Line = namedtuple('Line', 'method cable_count cables split_groups half_pe')
Bundle = namedtuple('Bundle', 'number cables')
TRAY_THICKNESS = 1.5
LADDER_STEP = 19.0


class Section(namedtuple('Section', 'name width height required_width lines bundles errors '
                         'count is_ladder fill_percent is_fire_resistant pe_errors')):
    __slots__ = ()

    @property
    def support_height(self):
        return LADDER_STEP if self.is_ladder else TRAY_THICKNESS


Source = namedtuple('Source', 'sheet header width_row height_row required_row type_row fill_row '
                    'cable_type_row')
BUNDLE_METHOD = u'П'
_FIRE_RESISTANT_MARKS = (u'FRLF', u'FRLS', u'FRHF')
_BUNDLE_TITLE = re.compile(u'пучок\\s*№\\s*(\\d+)', re.IGNORECASE)
_HEADERS = (('D', u'кол-во кл'), ('E', u'кол-во кабел'),
            ('F', u'кол-во жил'), ('H', u'сечение'), ('I', u'одного кабеля'),
            ('J', u'способ укладки'))
_PE_HEADERS = (('Z', u'pe/2'), ('AA', u'сечение pe'), ('AB', u'диаметр pe'))

_GROUP_SEPARATOR = re.compile(u'[;,](?:[^\\S\\n]*\\n)*|\\n')

try:
    _string = unicode
except NameError:
    _string = str


def _norm(value):
    if value is None or isinstance(value, CellError):
        return u''
    return u' '.join(_string(value).lower().split())


def recognize(sheet):
    header = None
    labels = {}
    for number in sorted(sheet.rows):
        row = sheet.rows[number]
        label = _norm(row.get('A'))
        for key, title in (('width', u'ширина лотка'), ('height', u'высота лотка'),
                           ('required', u'треб. ширина'), ('type', u'тип лотка'),
                           ('fill', u'заполняемость'), ('cable_type', u'тип кабеля')):
            if label.startswith(title):
                labels.setdefault(key, number)
        if header is None and all(text in _norm(row.get(col)) for col, text in _HEADERS):
            header = number
    if header and 'width' in labels and 'height' in labels:
        return Source(sheet, header, labels['width'], labels['height'], labels.get('required'),
                      labels.get('type'), labels.get('fill'), labels.get('cable_type'))
    return None


def find_sources(sheets):
    return [source for source in (recognize(sheet) for sheet in sheets) if source is not None]


def _number(value, integer=False, allow_zero=False):
    if isinstance(value, CellError):
        raise ValueError(value.message + u'. Пересчитайте и сохраните книгу')
    if value is None or isinstance(value, bool):
        raise ValueError(u'ожидается число')
    try:
        text = _string(value).strip().replace(u' ', u'').replace(u'\xa0', u'').replace(u',', u'.')
        number = float(text)
    except (ValueError, TypeError):
        raise ValueError(u'ожидается число')
    if math.isinf(number) or math.isnan(number) or number < 0 or (not allow_zero and number == 0):
        raise ValueError(u'ожидается {}'.format(
            u'неотрицательное число' if allow_zero else u'положительное число'))
    if integer and number != math.floor(number):
        raise ValueError(u'ожидается целое число')
    return int(number) if integer else number


def _name(row):
    name = [row.get(col) for col in ('K', 'L') if _norm(row.get(col))]
    return u' ({})'.format(u' / '.join(_string(value).strip() for value in name)) if name else u''


def _group_names(value, count):
    if value is None or isinstance(value, (CellError, bool)):
        return [u''] * count, False
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = _string(value).strip().replace(u'\r\n', u'\n').replace(u'\r', u'\n')
    parts = _GROUP_SEPARATOR.split(text) if count > 1 else [text.rstrip(u',;')]
    if len(parts) > 1 and not parts[-1]:
        parts.pop()
    names = [u' '.join(part.split()) for part in parts]
    names = [u'' if name in (u'-', u'–', u'—') else name for name in names]
    if len(names) == 1:
        return names * count, False
    return (names + [u''] * max(0, count - len(names)))[:count], True


class _SheetParser(object):
    def __init__(self, source, new_version):
        self.source = source
        self.new_version = new_version
        self.errors = []
        self.pe_errors = []
        self.lines = []
        self.bundles = {}
        self.bundle_headers = {}

    def error(self, number, col, row, message):
        self.errors.append(u'{}{}, строка {}{} — {}.'.format(col, number, number, _name(row), message))

    def number(self, number, col, row, integer=False, allow_zero=False):
        try:
            return _number(row.get(col), integer, allow_zero)
        except ValueError as error:
            self.error(number, col, row, error.args[0])
            return None

    def method(self, number, row, qty_col, qty, in_bundle):
        raw = row.get('J')
        if isinstance(raw, CellError):
            self.error(number, 'J', row, raw.message + u'. Пересчитайте и сохраните книгу')
            return None
        code = _norm(raw).upper()
        if code != BUNDLE_METHOD:
            try:
                code = _number(raw, integer=True, allow_zero=True)
            except ValueError:
                code = None
        allowed = (BUNDLE_METHOD,) if in_bundle else (1, 2, 3, 4)
        if code not in allowed:
            self.error(number, 'J', row, u'способ укладки {} недопустим при {}{} = {}'.format(
                u'«{}»'.format(raw) if _norm(raw) else u'не задан', qty_col, number, qty))
            return None
        return code

    def half_pe(self, number, row, flag, method, count, cores, phase_diameter):
        if flag != u'да':
            self.error(number, 'Z', row, u'для PE/2 выберите «Да» или «Нет»')
        elif method not in (1, 2) or cores != 1 or count != 5:
            self.error(number, 'Z', row, u'для PE/2 нужны 5 одножильных кабелей на КЛ '
                       u'со способом укладки 1 или 2')
        else:
            section = self.number(number, 'AA', row)
            diameter = self.number(number, 'AB', row)
            if diameter is not None and diameter > phase_diameter:
                self.error(number, 'AB', row, u'диаметр PE больше диаметра фазного кабеля')
            elif None not in (diameter, section):
                return Cable(diameter, 1, section, u'')
        return None

    def parse_row(self, number, row, bundle):
        pe_flag = None
        # The PE/2 dropdown source values (Z40:Z41) sit inside the bundle area.
        if self.new_version and bundle is None:
            raw_flag = row.get('Z')
            flag = _norm(raw_flag)
            if flag not in (u'', u'нет') or isinstance(raw_flag, CellError):
                pe_flag = flag
        first_error = len(self.errors)
        self.parse_cables(number, row, bundle, pe_flag)
        if pe_flag is not None:
            self.pe_errors.extend(self.errors[first_error:])

    def parse_cables(self, number, row, bundle, pe_flag):
        in_bundle = bundle is not None
        qty_col = 'E' if in_bundle else 'D'
        raw_qty = row.get(qty_col)
        if raw_qty is None or (not isinstance(raw_qty, CellError) and not _norm(raw_qty)):
            return
        qty = self.number(number, qty_col, row, integer=True, allow_zero=True)
        if not qty:
            return
        method = self.method(number, row, qty_col, qty, in_bundle)
        if method is None:
            return
        cores = self.number(number, 'F', row, integer=True)
        section = self.number(number, 'H', row)
        diameter = self.number(number, 'I', row)
        count = qty if in_bundle else self.number(number, 'E', row, integer=True)
        if None in (cores, section, diameter, count):
            return
        half_pe = None
        if pe_flag is not None:
            half_pe = self.half_pe(number, row, pe_flag, method, count, cores, diameter)
            if half_pe is None:
                return
        if (method in (1, 2)) != (cores == 1):
            self.error(number, 'J', row, u'способ {} несовместим с числом жил {}'.format(method, cores))
            return
        if method in (1, 2) and count not in (3, 4, 5):
            self.error(number, 'E', row, u'для треугольника нужны 3, 4 или 5 одножильных кабелей на КЛ')
            return
        if in_bundle and len(self.bundles[bundle]) + count > 9:
            self.error(number, 'E', row, u'в пучке №{} может быть не более 9 кабелей'.format(bundle))
            return
        names, split_groups = _group_names(row.get('K'), qty)
        cables = [Cable(diameter, cores, section, name) for name in names]
        if in_bundle:
            self.bundles[bundle].extend(cables)
        else:
            self.lines.append(Line(method, count, cables, split_groups, half_pe))

    def tray_kind(self):
        number = self.source.type_row
        if number is None:
            self.errors.append(u'На листе нет строки «Тип лотка».')
            return None
        row = self.source.sheet.rows[number]
        raw = row.get('B')
        if isinstance(raw, CellError):
            self.error(number, 'B', row, raw.message + u'. Пересчитайте и сохраните книгу')
            return None
        kind = _norm(raw)
        if kind.startswith(u'лестнич'):
            return True
        if kind.startswith((u'перфорир', u'неперфор', u'листов')):
            return False
        self.error(number, 'B', row, u'укажите лестничный или листовой тип лотка')
        return None

    def tray_fill(self):
        number = self.source.fill_row
        if number is None:
            self.errors.append(u'На листе нет строки «Заполняемость, %».')
            return None
        row = self.source.sheet.rows[number]
        value = row.get('B')
        if isinstance(value, _string):
            value = value.strip()
            if value.endswith(u'%'):
                value = value[:-1]
        return self.number(number, 'B', dict(row, B=value), allow_zero=True)

    def parse(self):
        source = self.source
        rows = source.sheet.rows
        bundle = None
        for number in sorted(rows):
            if number <= source.header:
                continue
            row = rows[number]
            label = _norm(row.get('A'))
            if label.startswith(u'примечани'):
                break
            title = _BUNDLE_TITLE.search(label)
            if title:
                bundle = int(title.group(1))
                if bundle in self.bundle_headers:
                    self.error(number, 'A', row, u'повторяется пучок №{}'.format(bundle))
                else:
                    self.bundle_headers[bundle] = number
                    self.bundles[bundle] = []
            self.parse_row(number, row, bundle)

        width = self.number(source.width_row, 'B', rows[source.width_row])
        height = self.number(source.height_row, 'B', rows[source.height_row])
        is_ladder = self.tray_kind()
        fill_percent = self.tray_fill()
        cable_type = _norm(rows.get(source.cable_type_row, {}).get('B')).upper()
        is_fire_resistant = any(mark in cable_type for mark in _FIRE_RESISTANT_MARKS)
        if width is not None and width <= 2 * TRAY_THICKNESS:
            self.error(source.width_row, 'B', rows[source.width_row],
                       u'ширина лотка должна быть больше 3 мм')
        support_height = LADDER_STEP if is_ladder else TRAY_THICKNESS
        if height is not None and is_ladder is not None and height <= support_height:
            self.error(source.height_row, 'B', rows[source.height_row],
                       u'высота лотка должна быть больше {} мм'.format(
                           u'19' if is_ladder else u'1,5'))
        required = None
        if source.required_row is not None:
            try:
                required = _number(rows[source.required_row].get('B'), allow_zero=True)
            except ValueError:
                pass
        bundles = [Bundle(number, self.bundles[number]) for number in sorted(self.bundles)
                   if self.bundles[number]]
        count = sum(len(line.cables) * line.cable_count for line in self.lines)
        count += sum(len(block.cables) for block in bundles)
        if not count and not self.errors:
            self.errors.append(u'На листе нет кабелей для размещения.')
        return Section(source.sheet.name, width, height, required, self.lines, bundles,
                       self.errors, count, is_ladder, fill_percent, is_fire_resistant, self.pe_errors)


def version_error(source, new_version):
    header = source.sheet.rows[source.header]
    missing = [col for col, text in _PE_HEADERS if text not in _norm(header.get(col))]
    if new_version and len(missing) == len(_PE_HEADERS):
        return u'Выбран лист старого формата. Укажите «Старая версия».'
    if new_version and missing:
        return u'В новом формате проверьте заголовки столбцов {}.'.format(u', '.join(missing))
    if not new_version and len(missing) < len(_PE_HEADERS):
        return u'На листе есть столбцы PE/2. Укажите «Новая версия».'
    return None


def parse_section(source, new_version=False):
    error = version_error(source, new_version)
    if error:
        return Section(source.sheet.name, None, None, None, [], [], [error], 0,
                       None, None, False, [])
    return _SheetParser(source, new_version).parse()
