from datetime import date
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile


CONTENT_TYPES = b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>'''
ROOT_RELATIONSHIPS = b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'''
WORKBOOK_RELATIONSHIPS = b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>'''
DEFAULT_STYLES = b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''


def column_name(index):
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _column_index(reference):
    letters = "".join(character for character in reference if character.isalpha())
    result = 0
    for character in letters:
        result = result * 26 + ord(character.upper()) - 64
    return result


class Worksheet:
    namespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"

    def __init__(self, *, widths, heights=None, merges=None, freeze_pane=None, orientation="portrait"):
        self.widths = widths
        self.heights = heights or {}
        self.merges = list(merges or ())
        self.freeze_pane = freeze_pane
        self.orientation = orientation
        self.cells = {}

    def cell(self, reference, value="", style=0, kind=None):
        self.cells[reference] = (value, style, kind)

    def merge(self, reference, value="", style=0, kind=None):
        self.merges.append(reference)
        self.cell(reference.split(":", 1)[0], value, style, kind)

    def to_xml(self):
        namespace = self.namespace
        ET.register_namespace("", namespace)
        root = ET.Element(f"{{{namespace}}}worksheet")
        sheet_properties = ET.SubElement(root, f"{{{namespace}}}sheetPr")
        ET.SubElement(sheet_properties, f"{{{namespace}}}pageSetUpPr", {"fitToPage": "1"})
        views = ET.SubElement(root, f"{{{namespace}}}sheetViews")
        view = ET.SubElement(views, f"{{{namespace}}}sheetView", {"workbookViewId": "0", "showGridLines": "1"})
        if self.freeze_pane:
            row = int("".join(character for character in self.freeze_pane if character.isdigit()))
            ET.SubElement(view, f"{{{namespace}}}pane", {
                "ySplit": str(row - 1), "topLeftCell": self.freeze_pane,
                "activePane": "bottomLeft", "state": "frozen",
            })
        ET.SubElement(root, f"{{{namespace}}}sheetFormatPr", {"defaultRowHeight": "15"})
        columns = ET.SubElement(root, f"{{{namespace}}}cols")
        for index, width in enumerate(self.widths, start=1):
            ET.SubElement(columns, f"{{{namespace}}}col", {
                "min": str(index), "max": str(index), "width": str(width), "customWidth": "1",
            })
        sheet_data = ET.SubElement(root, f"{{{namespace}}}sheetData")
        by_row = {}
        for reference, data in self.cells.items():
            row_number = int("".join(character for character in reference if character.isdigit()))
            by_row.setdefault(row_number, []).append((reference, data))
        for row_number in sorted(set(by_row) | set(self.heights)):
            attributes = {"r": str(row_number)}
            if row_number in self.heights:
                attributes.update({"ht": str(self.heights[row_number]), "customHeight": "1"})
            row_element = ET.SubElement(sheet_data, f"{{{namespace}}}row", attributes)
            for reference, (value, style, kind) in sorted(
                by_row.get(row_number, ()), key=lambda item: _column_index(item[0])
            ):
                cell_attributes = {"r": reference}
                if style:
                    cell_attributes["s"] = str(style)
                if kind == "formula":
                    cell = ET.SubElement(row_element, f"{{{namespace}}}c", cell_attributes)
                    ET.SubElement(cell, f"{{{namespace}}}f").text = str(value).lstrip("=")
                elif isinstance(value, date):
                    cell = ET.SubElement(row_element, f"{{{namespace}}}c", cell_attributes)
                    ET.SubElement(cell, f"{{{namespace}}}v").text = str((value - date(1899, 12, 30)).days)
                elif isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
                    cell = ET.SubElement(row_element, f"{{{namespace}}}c", cell_attributes)
                    ET.SubElement(cell, f"{{{namespace}}}v").text = str(value)
                else:
                    cell_attributes["t"] = "inlineStr"
                    cell = ET.SubElement(row_element, f"{{{namespace}}}c", cell_attributes)
                    inline = ET.SubElement(cell, f"{{{namespace}}}is")
                    text = ET.SubElement(inline, f"{{{namespace}}}t")
                    text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                    text.text = str(value or "")
        if self.merges:
            merge_cells = ET.SubElement(root, f"{{{namespace}}}mergeCells", {"count": str(len(self.merges))})
            for reference in self.merges:
                ET.SubElement(merge_cells, f"{{{namespace}}}mergeCell", {"ref": reference})
        ET.SubElement(root, f"{{{namespace}}}pageMargins", {
            "left": "0.3", "right": "0.3", "top": "0.609722222222222",
            "bottom": "0.370138888888889", "header": "0.3", "footer": "0.3",
        })
        ET.SubElement(root, f"{{{namespace}}}pageSetup", {
            "orientation": self.orientation, "paperSize": "9", "fitToWidth": "1", "fitToHeight": "1",
        })
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def build_xlsx_workbook(*, sheets, styles_xml=None):
    if not sheets:
        raise ValueError("An XLSX workbook requires at least one worksheet.")
    sheet_nodes = []
    relation_nodes = []
    override_nodes = []
    for index, (sheet_name, _sheet_xml) in enumerate(sheets, start=1):
        safe_sheet_name = escape(str(sheet_name)[:31], {'"': "&quot;"})
        sheet_nodes.append(f'<sheet name="{safe_sheet_name}" sheetId="{index}" r:id="rId{index}"/>')
        relation_nodes.append(
            f'<Relationship Id="rId{index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{index}.xml"/>'
        )
        override_nodes.append(
            f'<Override PartName="/xl/worksheets/sheet{index}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    style_relation_id = len(sheets) + 1
    workbook = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>{''.join(sheet_nodes)}</sheets></workbook>'''.encode()
    workbook_relationships = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{''.join(relation_nodes)}<Relationship Id="rId{style_relation_id}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>'''.encode()
    content_types = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>{''.join(override_nodes)}<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>'''.encode()
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", ROOT_RELATIONSHIPS)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_relationships)
        archive.writestr("xl/styles.xml", styles_xml or DEFAULT_STYLES)
        for index, (_sheet_name, sheet_xml) in enumerate(sheets, start=1):
            archive.writestr(f"xl/worksheets/sheet{index}.xml", sheet_xml)
    return output.getvalue()


def build_xlsx_package(*, sheet_name, sheet_xml, styles_xml=None):
    return build_xlsx_workbook(
        sheets=((sheet_name, sheet_xml),),
        styles_xml=styles_xml,
    )
