"""Read-only Excel verification for Report Center exports.

The production writer uses the standard library.  openpyxl is a test-only
reader, available in the bundled development runtime; it is not deployed.
"""
import copy
from datetime import date, datetime, timedelta
import hashlib
from io import BytesIO
from pathlib import Path
import struct
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
import zlib

try:
    import openpyxl
except ImportError:
    openpyxl = None
try:
    from PIL import Image
except ImportError:
    Image = None

from app.report_workbook import ReportWorkbookError, write_report


NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
      "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"}
HEADERS = ["編號", "時間（香港）", "裝置", "點位", "警報類型", "覆核", "數量", "抓拍圖", "AI 描述"]


def png_bytes(width=200, height=100):
    """A real, deterministic PNG fixture without an imaging dependency."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    raw = (b"\0" + b"\x22\x66\x99" * width) * height
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


@unittest.skipUnless(openpyxl is not None, "openpyxl is needed only for read-only development verification")
class ReportWorkbookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.output = self.root / "report.xlsx"
        self.context = {
            "tenant_name": "QA 客戶 & <公司>", "scope_label": "全部裝置 / QA",
            "start_date": "2026-10-01", "end_date": "2026-10-03", "time_basis": "recorded",
            "generated_at": "2026-10-14T16:20:00",
            "summary": {"total": 3, "confirmed": 1, "false_alarm": 1, "pending": 1,
                        "previous_total": 0, "change_percent": None},
            "types": [{"name": "猴子餵食", "total": 2, "confirmed": 1, "false_alarm": 0, "pending": 1},
                      {"name": "攀爬", "total": 2, "confirmed": 1, "false_alarm": 1, "pending": 0}],
            "days": [{"date": "2026-10-01", "count": 2}, {"date": "2026-10-02", "count": 0},
                     {"date": "2026-10-03", "count": 1}],
            "points": [{"device": "QA 裝置", "point": "01", "count": 2, "pending": 1},
                       {"device": "QA 裝置", "point": "02", "count": 1, "pending": 0}],
        }
        self.events = [
            {"id": 103, "time": "2026-10-03T23:59:59", "device": "QA 裝置", "point": "01",
             "types": ["猴子餵食"], "review": "pending", "description": "=HYPERLINK(\"https://invalid.test\",\"原文\")", "has_snapshot": True},
            {"id": 102, "time": "2026-10-01T08:00:00", "device": "QA 裝置", "point": "02",
             "types": ["攀爬"], "review": "false_alarm", "description": "畫面未見異常 & <確認>", "has_snapshot": False},
            {"id": 101, "time": "2026-10-01T00:00:00", "device": "QA 裝置", "point": "01",
             "types": ["猴子餵食", "攀爬"], "review": "confirmed", "description": "一人靠近動物；已確認警報。", "has_snapshot": True},
        ]
        self.image = self.root / "snapshot.png"
        self.image.write_bytes(png_bytes())
        self.snapshots = {103: {"path": str(self.image), "mime": "image/png"},
                          101: {"path": str(self.root / "missing.png"), "mime": "image/png"}}
        self.books = []

    def tearDown(self):
        for workbook in self.books:
            workbook.close()
        self.tmp.cleanup()

    def write(self, **kwargs):
        write_report(self.output, self.context, self.events, self.snapshots, **kwargs)
        self.assertTrue(self.output.is_file())
        return self.output

    def workbook(self, values=False):
        workbook = openpyxl.load_workbook(self.output, data_only=values, read_only=False)
        self.books.append(workbook)
        return workbook

    def all_text(self, workbook):
        return "\n".join(str(cell.value) for sheet in workbook for row in sheet for cell in row if cell.value is not None)

    def test_two_sheets_headers_metadata_and_source_data_are_preserved(self):
        inputs = copy.deepcopy((self.context, self.events, self.snapshots))
        original_hash = hashlib.sha256(self.image.read_bytes()).hexdigest()
        self.write()
        workbook = self.workbook()
        self.assertEqual(workbook.sheetnames, ["報表總覽", "事件詳細記錄"])
        detail = workbook["事件詳細記錄"]
        self.assertEqual([detail.cell(8, col).value for col in range(1, 10)], HEADERS)
        self.assertEqual(detail.max_row, 8 + len(self.events))
        self.assertIn(self.context["tenant_name"], self.all_text(workbook))
        self.assertIn("2026-10-01", self.all_text(workbook))
        self.assertIn("2026-10-03", self.all_text(workbook))
        self.assertEqual((self.context, self.events, self.snapshots), inputs)
        self.assertEqual(hashlib.sha256(self.image.read_bytes()).hexdigest(), original_hash)

    def test_each_event_has_quantity_one_hk_typed_time_and_leading_zero_point(self):
        self.write()
        detail = self.workbook()["事件詳細記錄"]
        for offset, event in enumerate(self.events, 9):
            self.assertEqual(str(detail.cell(offset, 1).value), str(event["id"]))
            self.assertIsInstance(detail.cell(offset, 2).value, datetime)
            self.assertEqual(detail.cell(offset, 2).value, datetime.fromisoformat(event["time"]))
            self.assertIn("hh:mm:ss", detail.cell(offset, 2).number_format.lower())
            self.assertEqual(detail.cell(offset, 4).value, event["point"])
            self.assertEqual(detail.cell(offset, 4).data_type, "s")
            self.assertEqual(detail.cell(offset, 7).value, 1)
            self.assertEqual(detail.cell(offset, 7).data_type, "n")
        self.assertEqual(detail["F9"].value, "待覆核")
        self.assertEqual(detail["F10"].value, "誤報")
        self.assertEqual(detail["F11"].value, "已確認")
        self.assertIn("猴子餵食", detail["E11"].value)
        self.assertIn("攀爬", detail["E11"].value)

    def test_formulas_have_correct_cached_kpis_and_literal_ai_descriptions(self):
        self.write()
        workbook = self.workbook()
        values = self.workbook(values=True)
        overview = values["報表總覽"]
        for cell, expected in {"A7": 3, "E7": 1, "I7": 1, "M7": 1}.items():
            self.assertEqual(overview[cell].value, expected)
        self.assertEqual(workbook["事件詳細記錄"]["I9"].value, self.events[0]["description"])
        self.assertEqual(workbook["事件詳細記錄"]["I9"].data_type, "s")
        for sheet in values:
            for row in sheet:
                for cell in row:
                    self.assertNotEqual(cell.data_type, "e", f"Formula error {sheet.title}!{cell.coordinate}: {cell.value}")
        note = str(overview["A10"].value)
        self.assertTrue("上期" in note or "前期" in note)
        self.assertNotIn("inf", note.lower())
        self.assertNotIn("nan", note.lower())

    def test_native_daily_chart_zero_days_and_multi_type_count_note(self):
        self.write()
        workbook = self.workbook(values=True)
        overview = workbook["報表總覽"]
        self.assertTrue(overview.column_dimensions["P"].hidden)
        self.assertEqual(len(overview._charts), 1)
        chart = overview._charts[0]
        self.assertEqual(chart.__class__.__name__, "LineChart")
        self.assertIsNone(chart.legend)
        text = self.all_text(workbook)
        self.assertTrue(("多" in text and "類型" in text) or ("重複" in text and "類型" in text), "Multi-type statistics need an explicit note")
        daily = {cell.value.date().isoformat(): overview.cell(cell.row, 13).value
                 for row in overview for cell in row
                 if cell.column == 9 and isinstance(cell.value, datetime)}
        self.assertEqual(daily, {day["date"]: day["count"] for day in self.context["days"]})
        with zipfile.ZipFile(self.output) as package:
            chart_xml = ET.fromstring(package.read("xl/charts/chart1.xml"))
            self.assertIsNotNone(chart_xml.find(".//c:lineChart", NS))
            refs = [node.text for node in chart_xml.findall(".//c:f", NS)]
            self.assertTrue(any("$P$" in ref for ref in refs))
            self.assertTrue(any("$M$" in ref for ref in refs))
            show_hidden = chart_xml.find(".//c:plotVisOnly", NS)
            self.assertIsNotNone(show_hidden)
            self.assertEqual(show_hidden.attrib.get("val"), "0")

    def test_type_and_point_statistics_reconcile_without_counting_objects(self):
        self.write()
        overview = self.workbook(values=True)["報表總覽"]
        for expected in self.context["types"]:
            labels = [row[0] for row in overview if row[0].value == expected["name"]]
            self.assertEqual(len(labels), 1)
            row = labels[0].row
            self.assertEqual([overview.cell(row, col).value for col in [4, 5, 6, 7]],
                             [expected[key] for key in ["total", "confirmed", "false_alarm", "pending"]])
        for expected in self.context["points"]:
            labels = [row[0] for row in overview if row[0].value == expected["point"]]
            self.assertEqual(len(labels), 1)
            row = labels[0].row
            self.assertEqual(overview.cell(row, 3).value, expected["device"])
            self.assertEqual(overview.cell(row, 6).value, expected["count"])

    def test_yearly_range_retains_every_day_and_dynamic_type_and_point_rows(self):
        first = date(2025, 10, 15)
        self.context["start_date"], self.context["end_date"] = first.isoformat(), "2026-10-14"
        self.context["days"] = [{"date": (first + timedelta(days=index)).isoformat(), "count": 0} for index in range(365)]
        self.context["types"] = [{"name": f"QA 類型 {index:02}", "total": 0, "confirmed": 0, "false_alarm": 0, "pending": 0} for index in range(30)]
        self.context["points"] = [{"point": f"QA 點位 {index:03}", "device": "QA 裝置", "count": 0, "pending": 0} for index in range(70)]
        self.context["summary"] = {"total": 0, "confirmed": 0, "false_alarm": 0, "pending": 0, "previous_total": 0, "change_percent": None}
        self.events, self.snapshots = [], {}
        self.write()
        overview = self.workbook(values=True)["報表總覽"]
        daily = {cell.value.date().isoformat(): overview.cell(cell.row, 13).value
                 for row in overview for cell in row
                 if cell.column == 9 and isinstance(cell.value, datetime)}
        self.assertEqual(daily, {day["date"]: 0 for day in self.context["days"]})
        visible_text = self.all_text(self.workbook(values=True))
        for entry in self.context["types"] + self.context["points"]:
            self.assertIn(entry.get("name", entry.get("point")), visible_text)
        self.assertEqual(len(overview._charts), 1)
        self.assertIn("不代表", visible_text)

    def test_progress_reports_completed_rows_and_callback_can_cancel_work(self):
        calls = []
        self.write(progress=lambda completed, total: calls.append((completed, total)))
        self.assertTrue(calls)
        self.assertEqual(calls[-1], (len(self.events), len(self.events)))
        self.assertEqual([completed for completed, _ in calls], sorted(completed for completed, _ in calls))
        self.assertTrue(all(0 <= completed <= total == len(self.events) for completed, total in calls))
        class StopExport(RuntimeError):
            pass
        def stop(completed, total):
            raise StopExport("cancelled by worker")
        with self.assertRaises(StopExport):
            self.write(progress=stop)

    def test_template_format_freeze_filter_and_alternating_detail_rows(self):
        self.write()
        workbook = self.workbook()
        detail = workbook["事件詳細記錄"]
        self.assertEqual(str(detail.freeze_panes), "A9")
        self.assertEqual(detail.auto_filter.ref, "A8:I11")
        self.assertEqual(detail.column_dimensions["D"].width, 22)
        self.assertGreaterEqual(detail.column_dimensions["H"].width, 40)
        self.assertGreaterEqual(detail.column_dimensions["I"].width, 48)
        self.assertGreaterEqual(detail.row_dimensions[9].height, 132)
        self.assertNotEqual(detail["A9"].fill.fgColor.rgb, detail["A10"].fill.fgColor.rgb)
        self.assertIn("A1:I2", [str(item) for item in detail.merged_cells])
        self.assertFalse(detail.sheet_view.showGridLines)

    def test_snapshot_is_embedded_at_correct_row_and_preserves_aspect_ratio(self):
        self.write()
        detail = self.workbook()["事件詳細記錄"]
        self.assertEqual(len(detail._images), 1)
        image = detail._images[0]
        self.assertEqual(image.anchor._from.col, 7)
        self.assertEqual(image.anchor._from.row, 8)
        with zipfile.ZipFile(self.output) as package:
            image_names = [name for name in package.namelist() if name.startswith("xl/media/")]
            self.assertEqual(len(image_names), 1)
            self.assertEqual(package.read(image_names[0]), self.image.read_bytes())
            anchors = [anchor for name in package.namelist()
                       if name.startswith("xl/drawings/drawing") and name.endswith(".xml")
                       for anchor in ET.fromstring(package.read(name))
                       if anchor.find("xdr:pic", NS) is not None]
            self.assertEqual(len(anchors), 1)
            anchor = anchors[0]
            extent = anchor.find("xdr:ext", NS)
            if extent is not None:
                width, height = int(extent.attrib["cx"]), int(extent.attrib["cy"])
            else:
                start, end = anchor.find("xdr:from", NS), anchor.find("xdr:to", NS)
                self.assertEqual(start.find("xdr:col", NS).text, end.find("xdr:col", NS).text)
                self.assertEqual(start.find("xdr:row", NS).text, end.find("xdr:row", NS).text)
                width = int(end.find("xdr:colOff", NS).text) - int(start.find("xdr:colOff", NS).text)
                height = int(end.find("xdr:rowOff", NS).text) - int(start.find("xdr:rowOff", NS).text)
            self.assertAlmostEqual(width / height, 2.0, delta=0.02)
            self.assertLessEqual(width / 9525, 281)
            self.assertLessEqual(height / 9525, 159)
        self.assertTrue(detail["H11"].value, "Unavailable snapshots need a visible note")

    def test_images_can_be_omitted_without_false_attachment_claim(self):
        self.write(include_images=False)
        detail = self.workbook()["事件詳細記錄"]
        self.assertEqual(detail._images, [])
        self.assertTrue(detail["H9"].value)
        with zipfile.ZipFile(self.output) as package:
            self.assertFalse(any(name.startswith("xl/media/") for name in package.namelist()))

    def test_truncated_image_container_is_reported_without_embedding_broken_image(self):
        self.image.write_bytes(png_bytes()[:24])
        self.write()
        detail = self.workbook()["事件詳細記錄"]
        self.assertEqual(detail._images, [])
        self.assertEqual(detail["H9"].value, "抓拍圖無法讀取")
        with zipfile.ZipFile(self.output) as package:
            self.assertFalse(any(name.startswith("xl/media/") for name in package.namelist()))

    @unittest.skipUnless(Image is not None, "Pillow is needed only to generate the JPEG test fixture")
    def test_real_jpeg_is_embedded_unchanged_and_incomplete_jpeg_is_an_explicit_note(self):
        fixture = BytesIO()
        Image.new("RGB", (120, 240), "#226699").save(fixture, format="JPEG")
        data = fixture.getvalue()
        self.image = self.root / "snapshot.jpg"
        self.image.write_bytes(data)
        self.snapshots[103] = {"path": str(self.image), "mime": "image/jpeg"}
        self.write()
        detail = self.workbook()["事件詳細記錄"]
        self.assertEqual(len(detail._images), 1)
        image = detail._images[0]
        self.assertEqual(image.anchor._from.col, 7)
        self.assertEqual(image.anchor._from.row, 8)
        self.assertAlmostEqual(image.anchor.ext.cx / image.anchor.ext.cy, 0.5, delta=0.01)
        with zipfile.ZipFile(self.output) as package:
            name = next(name for name in package.namelist() if name.startswith("xl/media/"))
            self.assertEqual(package.read(name), data)
        self.image.write_bytes(data[:-2])
        self.write()
        detail = self.workbook()["事件詳細記錄"]
        self.assertEqual(detail._images, [])
        self.assertEqual(detail["H9"].value, "抓拍圖無法讀取")

    def test_excel_utf16_cell_limit_has_a_clear_error_instead_of_silent_truncation(self):
        self.events[0]["description"] = "x" * 32767
        self.write()
        self.assertEqual(len(self.workbook()["事件詳細記錄"]["I9"].value), 32767)
        for text in ["x" * 32768, "😀" * 16384]:
            self.events[0]["description"] = text
            with self.assertRaisesRegex(ReportWorkbookError, "32,767"):
                self.write()

    def test_empty_export_is_valid_and_has_no_phantom_events_or_images(self):
        self.events = []
        self.snapshots = {}
        self.context["summary"] = {"total": 0, "confirmed": 0, "false_alarm": 0, "pending": 0,
                                   "previous_total": 0, "change_percent": None}
        self.context["types"], self.context["points"] = [], []
        for day in self.context["days"]:
            day["count"] = 0
        self.write()
        workbook = self.workbook(values=True)
        overview, detail = workbook["報表總覽"], workbook["事件詳細記錄"]
        self.assertEqual(detail.max_row, 8)
        self.assertEqual(detail.auto_filter.ref, "A8:I8")
        self.assertEqual(detail._images, [])
        for cell in ["A7", "E7", "I7", "M7"]:
            self.assertEqual(overview[cell].value, 0)

    def test_xml_is_well_formed_source_text_is_literal_and_reference_data_is_absent(self):
        descriptions = ["+SUM(1,2)", "-cmd|' /C invalid'!A0", "@SUM(A1:A3)"]
        for event, text in zip(self.events, descriptions):
            event["description"] = text + "\x00\x0b安全 & <字>"
        self.write()
        workbook = self.workbook()
        for offset, expected in enumerate(descriptions, 9):
            cell = workbook["事件詳細記錄"].cell(offset, 9)
            self.assertEqual(cell.data_type, "s")
            self.assertIn(expected, cell.value)
            self.assertIn("安全 & <字>", cell.value)
        with zipfile.ZipFile(self.output) as package:
            self.assertIsNone(package.testzip())
            for name in package.namelist():
                if name.endswith((".xml", ".rels")):
                    xml = package.read(name)
                    ET.fromstring(xml)
                    self.assertNotIn("藍鋼保安顧問有限公司".encode(), xml)
                    self.assertNotIn(b"Blu-AiEdge@16-SF-NB", xml)
                    if name.endswith(".rels"):
                        self.assertNotIn(b'TargetMode="External"', xml)


    def test_english_fixed_text_formulas_chart_and_mask_notes(self):
        self.context.update(language='en', tenant_name='QA Customer', scope_label='All devices / All cameras')
        for item in self.context['types']:
            item['name_en'] = {'猴子餵食': 'Monkey feeding', '攀爬': 'Climbing'}[item['name']]
        for item in self.context['points']:
            item['device'] = 'QA Device'
        for event in self.events:
            event.update(device='QA Device', description='English description', types_en=[{'猴子餵食': 'Monkey feeding', '攀爬': 'Climbing'}[name] for name in event['types']])
        self.snapshots[101] = {'note': '人臉馬賽克處理中，未附圖片'}
        self.write()
        book = self.workbook()
        self.assertEqual(book.sheetnames, ['Report Overview', 'Event Details'])
        detail = book['Event Details']
        self.assertEqual(detail['F9'].value, 'Pending review')
        self.assertEqual(detail['F10'].value, 'False alarm')
        self.assertEqual(detail['F11'].value, 'Confirmed')
        self.assertEqual(detail['H11'].value, 'Face masking in progress; image withheld')
        self.assertEqual(len(detail._images), 1)
        self.assertEqual(detail['D9'].value, '01')
        self.assertEqual(detail['D9'].data_type, 's')
        self.assertIn("'Event Details'!", book['Report Overview']['E7'].value)
        self.assertIn('"Confirmed"', book['Report Overview']['E7'].value)
        import re
        self.assertIsNone(re.search('[\u3400-\u9fff]', self.all_text(book)))
        values = self.workbook(values=True)
        self.assertEqual(values['Report Overview']['A7'].value, 3)
        self.assertEqual(values['Report Overview']['E7'].value, 1)
        with zipfile.ZipFile(self.output) as package:
            chart = package.read('xl/charts/chart1.xml').decode()
            self.assertIn("'Report Overview'!", chart)
            self.assertNotIn('報表總覽', chart)
            self.assertIn('Alerts', chart)

    def test_english_does_not_translate_business_names_or_change_source_inputs(self):
        self.context['language'] = 'en'
        before = copy.deepcopy((self.context, self.events, self.snapshots))
        self.write()
        text = self.all_text(self.workbook())
        self.assertIn('QA 客戶 & <公司>', text)
        self.assertIn('QA 裝置', text)
        self.assertEqual((self.context, self.events, self.snapshots), before)

if __name__ == "__main__":
    unittest.main()
