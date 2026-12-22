"""author:AI_orion 按老站镜像检索表导出：一条目一行，标签拆成列。"""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from datetime import datetime
from xml.sax.saxutils import escape

from pucaibot.common.dc import exec_op
from pucaibot.services.onsite import live

_FIXED = ("GUID", "文件名", "操作时间", "项目", "现场版本", "描述", "操作人")
_REQUIRED_TAGS = ("服务", "业务")
_OPERATOR = "操作人"
_OPTIONS = ("项目", "现场版本")
_GUID_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"
_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_NS_OD_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"


def _tags(note: dict) -> dict[str, list[str]]:
    raw = note.get("标签") if isinstance(note.get("标签"), dict) else {}
    out: dict[str, list[str]] = {}
    for kind, vals in raw.items():
        name = str(kind or "").strip()
        if not name:
            continue
        items = vals if isinstance(vals, list) else [vals]
        bucket: list[str] = []
        seen: set[str] = set()
        for val in items:
            text = str(val or "").strip()
            low = text.lower()
            if not text or low in seen:
                continue
            seen.add(low)
            bucket.append(text)
        if bucket:
            out[name] = bucket
    return out


def _fingerprint(note: dict) -> str:
    tags = _tags(note)
    parts = []
    for kind in sorted(tags, key=lambda key: str(key).lower()):
        vals = sorted({item.strip().lower() for item in tags[kind] if str(item).strip()})
        if vals:
            parts.append(str(kind).strip().lower() + ":" + ",".join(vals))
    return "|".join(parts)


def _valid_guid(value) -> str:
    text = str(value or "").strip()
    if re.fullmatch(r"[0-9a-zA-Z]{20}", text):
        return text.lower()
    return ""


def _option_values(raw) -> list[str]:
    # author:AI_orion 项目和现场版本与旧站一样：列表、JSON 数组或顿号逗号都拆成多个值
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        text = str(raw or "").strip()
        if not text:
            return []
        parsed = None
        if text.startswith("["):
            try:
                import json

                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
        items = parsed if isinstance(parsed, list) else re.split(r"[,，、;/|]+", text)
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        low = text.lower()
        if not text or low in seen:
            continue
        seen.add(low)
        out.append(text)
    return out


def _has_note(note: dict) -> bool:
    for key in ("项目", "描述", "现场版本", "操作时间", "补充"):
        if str(note.get(key) or "").strip():
            return True
    return bool(_tags(note))


def _cluster_key(item: dict) -> str:
    # author:AI_orion 与旧站相同：合法 guid 成组；没有 guid 时按项目、描述、版本、当天和标签
    note = (item or {}).get("note") if isinstance((item or {}).get("note"), dict) else {}
    guid = _valid_guid(note.get("guid"))
    if guid:
        return "g:" + guid
    name = str((item or {}).get("filename") or "").replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
    if not _has_note(note):
        return "f:" + (name or "unknown")
    project = "、".join(sorted(_option_values(note.get("项目")), key=str.lower)).lower()
    desc = str(note.get("描述") or "").strip().lower()
    version = "、".join(sorted(_option_values(note.get("现场版本")), key=str.lower)).lower()
    day = str(note.get("操作时间") or "").strip()
    day = day[:10] if len(day) >= 10 else day
    return "n:" + "\n".join([project, desc, version, day, _fingerprint(note)])


def _from_key(key: str) -> str:
    digest = hashlib.sha256((key or "unknown").encode("utf-8")).digest()
    return "".join(_GUID_ALPHABET[digest[i] % 36] for i in range(20))


def _with_display_guids(items: list[dict]) -> list[dict]:
    # author:AI_orion 旧站导出前先补展示 guid：已有 20 位沿用，否则用聚类键散列
    guid_by_key: dict[str, str] = {}
    for item in items:
        key = _cluster_key(item)
        if key in guid_by_key:
            continue
        note = (item or {}).get("note") if isinstance((item or {}).get("note"), dict) else {}
        guid_by_key[key] = _valid_guid(note.get("guid")) or _from_key(key)
    out: list[dict] = []
    for item in items:
        row = dict(item or {})
        note = dict(row.get("note") or {})
        if not _valid_guid(note.get("guid")):
            note["guid"] = guid_by_key[_cluster_key(row)]
        row["note"] = note
        out.append(row)
    return out


def _clusters(items: list[dict]) -> list[list[dict]]:
    # author:AI_orion 先按展示 guid 成组，标签指纹不同的再拆开
    shown = _with_display_guids(items)
    groups: dict[str, list[dict]] = {}
    order: list[str] = []
    for item in shown:
        key = _cluster_key(item)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(item)
    out: list[list[dict]] = []
    for key in order:
        buckets: dict[str, list[dict]] = {}
        keys: list[str] = []
        for item in groups[key]:
            fp = _fingerprint((item or {}).get("note") or {})
            if fp not in buckets:
                buckets[fp] = []
                keys.append(fp)
            buckets[fp].append(item)
        for fp in keys:
            out.append(buckets[fp])
    return out


def _push(bucket: list[str], seen: set[str], values) -> None:
    for val in values:
        text = str(val or "").strip()
        low = text.lower()
        if not text or low in seen:
            continue
        seen.add(low)
        bucket.append(text)


def _merge(group: list[dict]) -> dict:
    merged: dict = {}
    tags: dict[str, list[str]] = {}
    seen_tags: dict[str, set[str]] = {}
    options: dict[str, list[str]] = {key: [] for key in _OPTIONS}
    option_seen: dict[str, set[str]] = {key: set() for key in _OPTIONS}
    for item in group:
        note = (item or {}).get("note") if isinstance((item or {}).get("note"), dict) else {}
        for key in ("描述", "操作时间", "guid", "补充"):
            val = str(note.get(key) or "").strip()
            if val and not str(merged.get(key) or "").strip():
                merged[key] = val
        for key in _OPTIONS:
            _push(options[key], option_seen[key], _option_values(note.get(key)))
        for kind, vals in _tags(note).items():
            bucket = tags.setdefault(kind, [])
            _push(bucket, seen_tags.setdefault(kind, set()), vals)
    for key in _OPTIONS:
        if options[key]:
            merged[key] = "、".join(options[key])
    if tags:
        merged["标签"] = tags
    return merged


def _person(value: str) -> str:
    # author:AI_orion 与旧站展示一致：操作人只留工号和中文名
    text = str(value or "").strip()
    parts = text.split()
    uid = parts[0] if parts and parts[0].isdigit() else ""
    rest = parts[1:] if uid else parts
    names = [part for part in rest if not re.fullmatch(r"[A-Za-z][A-Za-z.'\-]*", part)]
    if uid and names:
        return " ".join([uid] + names)
    if uid:
        return uid
    return " ".join(names) if names else text


def _guid(group: list[dict], note: dict) -> str:
    text = _valid_guid(note.get("guid"))
    if text:
        return text
    return _from_key(_cluster_key(group[0]) if group else "unknown")


def _filenames(group: list[dict]) -> str:
    names: list[str] = []
    seen: set[str] = set()
    for item in group:
        name = str((item or {}).get("filename") or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
        low = name.lower()
        if not name or low in seen:
            continue
        seen.add(low)
        names.append(name)
    return "\n".join(names)


def _tag_kinds(items: list[dict]) -> list[str]:
    seen: set[str] = set()
    extra: list[str] = []
    for item in items:
        for kind in _tags((item or {}).get("note") or {}):
            name = str(kind or "").strip()
            if not name or name == _OPERATOR or name.lower() in seen:
                continue
            seen.add(name.lower())
            extra.append(name)
    ordered = list(_REQUIRED_TAGS)
    marks = {kind.lower() for kind in _REQUIRED_TAGS}
    rest = [kind for kind in extra if kind.lower() not in marks]
    rest.sort(key=str.lower)
    ordered.extend(rest)
    return ordered


def image_table(items: list[dict]) -> tuple[list[str], list[list[str]]]:
    # author:AI_orion 列顺序与老站一致：GUID、文件名、操作时间、项目、现场版本、描述、操作人，再按标签类型分列
    clusters = _clusters(items)
    kinds = _tag_kinds(items)
    has_extra = any(str(_merge(group).get("补充") or "").strip() for group in clusters)
    headers = list(_FIXED) + kinds
    if has_extra:
        headers.append("补充")
    body: list[list[str]] = []
    for group in clusters:
        note = _merge(group)
        tags = _tags(note)
        row = [
            _guid(group, note),
            _filenames(group),
            str(note.get("操作时间") or "").strip(),
            str(note.get("项目") or "").strip(),
            str(note.get("现场版本") or "").strip(),
            str(note.get("描述") or "").strip(),
            "、".join(_person(item) for item in (tags.get(_OPERATOR) or [])),
        ]
        for kind in kinds:
            row.append("、".join(tags.get(kind) or []))
        if has_extra:
            row.append(str(note.get("补充") or "").strip())
        body.append(row)
    return headers, body


def _rows(query: dict) -> tuple[list[str], list[list[str]]]:
    # author:AI_orion 导出忽略分页，命中的文件全部进表
    filters = {key: value for key, value in (query or {}).items() if key not in {"page", "page_size", "guid", "_", "include_tags"}}
    if live.available():
        return image_table(live.filter_items(live.load_items(), filters))
    found = exec_op("onsite.images.list", filters) or {"items": []}
    items = []
    for row in found.get("items") or []:
        tags = row.get("tags") if isinstance(row.get("tags"), dict) else {}
        items.append({
            "filename": row.get("filename") or "",
            "note": {
                "guid": row.get("guid") or "",
                "项目": row.get("project") or "",
                "现场版本": row.get("site_version") or "",
                "描述": row.get("description") or "",
                "操作时间": row.get("op_time") or "",
                "补充": row.get("extra") or "",
                "标签": tags,
            },
        })
    return image_table(items)


def _col_letter(index: int) -> str:
    n = int(index) + 1
    out: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(65 + rem))
    return "".join(reversed(out))


def _cell(ref: str, value: str, style: int) -> str:
    text = _ILLEGAL_XML.sub("", value or "")
    if len(text) > 32767:
        text = text[:32767]
    text = escape(text).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "&#10;")
    space = ' xml:space="preserve"' if text[:1].isspace() or text[-1:].isspace() or "&#10;" in text else ""
    return f'<c r="{ref}" t="inlineStr" s="{style}"><is><t{space}>{text}</t></is></c>'


def _zip(parts: list[tuple[str, str]]) -> bytes:
    # author:AI_orion 按 DOS 属性打包，避免部分 Excel 把 Unix zip 当成损坏文件
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=False) as archive:
        for name, xml in parts:
            info = zipfile.ZipInfo(filename=name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 0
            info.external_attr = 0
            info.extra = b""
            archive.writestr(info, xml.encode("utf-8"))
    return buf.getvalue()


def _col_width(header: str, rows: list[list[str]], col: int) -> str:
    widest = len(header)
    for row in rows:
        if col >= len(row):
            continue
        for part in str(row[col] or "").splitlines() or [""]:
            widest = max(widest, len(part))
    width = min(max(widest * 1.4, 10), 42)
    return f'<col min="{col + 1}" max="{col + 1}" width="{width:.1f}" customWidth="1"/>'


def write_xlsx(headers: list[str], rows: list[list[str]], sheet_name: str = "镜像检索") -> bytes:
    # author:AI_orion 工作簿结构和旧站一致：冻结首行、按内容设列宽、换行用 &#10;
    cols = list(headers or ["GUID"])
    body = [list(row) for row in rows]
    for row in body:
        if len(row) < len(cols):
            row.extend([""] * (len(cols) - len(row)))
        elif len(row) > len(cols):
            del row[len(cols):]
    n_cols = max(len(cols), 1)
    last_col = _col_letter(n_cols - 1)
    last_row = max(len(body) + 1, 1)
    spans = f' spans="1:{n_cols}"'
    header = "".join(_cell(f"{_col_letter(i)}1", title, 1) for i, title in enumerate(cols))
    data = [f'<row r="1"{spans}>{header}</row>']
    for ridx, row in enumerate(body, start=2):
        cells = "".join(_cell(f"{_col_letter(c)}{ridx}", row[c], 2) for c in range(len(cols)))
        data.append(f'<row r="{ridx}"{spans}>{cells}</row>')
    col_xml = "".join(_col_width(cols[i] if i < len(cols) else "", body, i) for i in range(len(cols)))
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<worksheet xmlns="{_NS_MAIN}" xmlns:r="{_NS_OD_REL}">'
        f'<dimension ref="A1:{last_col}{last_row}"/>'
        '<sheetViews><sheetView tabSelected="1" workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        '<selection pane="bottomLeft" activeCell="A2" sqref="A2"/>'
        "</sheetView></sheetViews>"
        '<sheetFormatPr defaultRowHeight="15"/>'
        f"<cols>{col_xml}</cols>"
        f'<sheetData>{"".join(data)}</sheetData>'
        '<pageMargins left="0.75" right="0.75" top="1" bottom="1" header="0.5" footer="0.5"/>'
        "</worksheet>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<styleSheet xmlns="{_NS_MAIN}">'
        '<fonts count="2">'
        '<font><sz val="11"/><color theme="1"/><name val="Calibri"/><family val="2"/><scheme val="minor"/></font>'
        '<font><b/><sz val="11"/><color theme="1"/><name val="Calibri"/><family val="2"/><scheme val="minor"/></font>'
        "</fonts>"
        '<fills count="2"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="3">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
        '<alignment wrapText="1" vertical="center"/>'
        "</xf>"
        "</cellXfs>"
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        "</styleSheet>"
    )
    workbook = (
        f'<workbook xmlns="{_NS_MAIN}">'
        "<workbookPr/>"
        "<workbookProtection/>"
        "<bookViews>"
        '<workbookView visibility="visible" minimized="0" showHorizontalScroll="1" '
        'showVerticalScroll="1" showSheetTabs="1" tabRatio="600" firstSheet="0" '
        'activeTab="0" autoFilterDateGrouping="1"/>'
        "</bookViews>"
        "<sheets>"
        f'<sheet xmlns:r="{_NS_OD_REL}" name="{escape(sheet_name)}" sheetId="1" state="visible" r:id="rId1"/>'
        "</sheets>"
        "<definedNames/>"
        '<calcPr calcId="124519" fullCalcOnLoad="1"/>'
        "</workbook>"
    )
    core = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        "<cp:coreProperties "
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        "<dc:creator>PUC AI Bot</dc:creator>"
        "<cp:lastModifiedBy>PUC AI Bot</cp:lastModifiedBy>"
        '<dcterms:created xsi:type="dcterms:W3CDTF">2020-01-01T00:00:00Z</dcterms:created>'
        '<dcterms:modified xsi:type="dcterms:W3CDTF">2020-01-01T00:00:00Z</dcterms:modified>'
        "</cp:coreProperties>"
    )
    app = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        "<Properties "
        'xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
        'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
        "<Application>Microsoft Excel</Application>"
        "<DocSecurity>0</DocSecurity>"
        "<HeadingPairs><vt:vector size=\"2\" baseType=\"variant\">"
        "<vt:variant><vt:lpstr>Worksheets</vt:lpstr></vt:variant>"
        "<vt:variant><vt:i4>1</vt:i4></vt:variant>"
        "</vt:vector></HeadingPairs>"
        "<TitlesOfParts><vt:vector size=\"1\" baseType=\"lpstr\">"
        f"<vt:lpstr>{escape(sheet_name)}</vt:lpstr>"
        "</vt:vector></TitlesOfParts>"
        "</Properties>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Types xmlns="{_NS_CT}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{_NS_PKG_REL}">'
        f'<Relationship Id="rId1" Type="{_NS_OD_REL}/officeDocument" Target="xl/workbook.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
        "</Relationships>"
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{_NS_PKG_REL}">'
        f'<Relationship Id="rId1" Type="{_NS_OD_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rId2" Type="{_NS_OD_REL}/styles" Target="styles.xml"/>'
        "</Relationships>"
    )
    return _zip([
        ("[Content_Types].xml", content_types),
        ("_rels/.rels", rels),
        ("docProps/app.xml", app),
        ("docProps/core.xml", core),
        ("xl/workbook.xml", workbook),
        ("xl/_rels/workbook.xml.rels", workbook_rels),
        ("xl/styles.xml", styles),
        ("xl/worksheets/sheet1.xml", sheet),
    ])


def xlsx_bytes(query: dict) -> tuple[bytes, str]:
    headers, rows = _rows(query)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return write_xlsx(headers, rows), f"镜像检索-{stamp}.xlsx"
