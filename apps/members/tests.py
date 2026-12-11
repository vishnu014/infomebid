"""Excel import, duplicate detection, ZIP photo matching, image validation, reports."""
import io
import shutil
import tempfile
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from openpyxl import Workbook, load_workbook
from PIL import Image

from apps.auctions.models import Member
from apps.auctions.tests.helpers import PASSWORD, make_auction

from .models import ImportBatch
from .services import importer
from .services.images import ImageRejected, process_image

TMP_MEDIA = tempfile.mkdtemp()
TMP_STAGE = tempfile.mkdtemp()


def xlsx(rows, header=("Member ID", "Full Name", "Photo Filename", "Category", "Skill", "Description", "Base Price")):
    wb = Workbook()
    ws = wb.active
    ws.title = "Members"
    ws.append(list(header))
    for r in rows:
        ws.append(list(r))
    out = io.BytesIO()
    wb.save(out)
    return SimpleUploadedFile("members.xlsx", out.getvalue())


def jpeg(color="red", size=(300, 200)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


def zipped(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return SimpleUploadedFile("photos.zip", out.getvalue(), content_type="application/zip")


@override_settings(MEDIA_ROOT=TMP_MEDIA, IMPORT_STAGING_DIR=TMP_STAGE)
class ImportTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)
        shutil.rmtree(TMP_STAGE, ignore_errors=True)

    def setUp(self):
        self.event, self.admin, *_ = make_auction(members=0, start=False)

    def test_template_has_expected_columns(self):
        wb = load_workbook(io.BytesIO(importer.build_template()))
        self.assertEqual([c.value for c in wb["Members"][1]], importer.COLUMNS)

    def test_preview_validates_and_commit_imports_with_photos(self):
        rows = [("MEM001", "Asha Rao", "MEM001.jpg", "Design", "Bowler", "", 1),
                ("MEM002", "Dev Iyer", "", "Ops", "", "", 2),
                ("MEM002", "Duplicate", "", "", "", "", 1),      # duplicate in file
                ("", "No Id", "", "", "", "", 1),                 # missing id
                ("MEM004", "", "", "", "", "", 1),                # missing name
                ("MEM005", "Bad Price", "", "", "", "", "abc"),  # invalid price
                ("MEM 6", "Bad Code", "", "", "", "", 1)]         # invalid id
        photos = zipped({"MEM001.jpg": jpeg(), "nested/dir/MEM002.PNG": jpeg("blue"), "../evil.jpg": jpeg(),
                         "notes.txt": b"hello", "broken.jpg": b"not an image"})
        batch = importer.parse_excel(self.event, xlsx(rows), self.admin, photos)
        self.assertEqual((batch.total_rows, batch.valid_rows, batch.invalid_rows), (7, 2, 5))
        self.assertEqual(Member.objects.filter(event=self.event).count(), 0)  # nothing saved before commit
        by_code = {r["code"]: r for r in batch.rows}
        self.assertEqual(by_code["MEM001"]["photo_key"], "mem001.jpg")
        self.assertEqual(by_code["MEM002"]["photo_key"], "mem002.png")  # matched by member id, path stripped
        messages = " ".join(batch.errors.values_list("message", flat=True))
        self.assertIn("not an image", messages)
        self.assertIn("Not a valid image", messages)
        created, skipped = importer.commit(batch, self.admin)
        self.assertEqual(created, 2)
        m = Member.objects.get(event=self.event, member_code="MEM001")
        self.assertTrue(m.photo)
        self.assertEqual(Member.objects.get(member_code="MEM002").base_price, 2)
        with self.assertRaises(ValueError):
            importer.commit(batch, self.admin)  # cannot commit twice

    def test_reimport_flags_existing_members_and_duplicate_file(self):
        f = xlsx([("A1", "One", "", "", "", "", 1)])
        importer.commit(importer.parse_excel(self.event, f, self.admin), self.admin)
        f.seek(0)
        batch = importer.parse_excel(self.event, f, self.admin)
        self.assertEqual(batch.valid_rows, 0)
        self.assertTrue(batch.errors.filter(message__icontains="already imported").exists())
        self.assertTrue(batch.errors.filter(message__icontains="Already exists").exists())

    def test_missing_required_column(self):
        with self.assertRaises(ValueError):
            importer.parse_excel(self.event, xlsx([("x",)], header=("Name only",)), self.admin)

    def test_bulk_photo_matching(self):
        Member.objects.create(event=self.event, member_code="MEM010", full_name="Ten", photo_filename="ten-face.jpg")
        Member.objects.create(event=self.event, member_code="MEM011", full_name="Eleven")
        files = [SimpleUploadedFile("ten-face.jpg", jpeg()), SimpleUploadedFile("MEM011.png", jpeg("green")),
                 SimpleUploadedFile("stranger.jpg", jpeg())]
        batch = importer.bulk_photos(self.event, self.admin, files=files)
        self.assertEqual(batch.photos_matched, 2)
        self.assertEqual(batch.summary["unmatched"], ["stranger.jpg"])
        img = Image.open(Member.objects.get(member_code="MEM011").photo.path)
        self.assertEqual(img.size, (640, 640))  # resized + cropped

    def test_image_validation(self):
        with self.assertRaises(ImageRejected):
            process_image(b"GIF89a-not-really")
        self.assertTrue(process_image(jpeg()).startswith(b"\xff\xd8"))

    def test_admin_import_views(self):
        c = Client()
        c.login(username=self.admin.username, password=PASSWORD)
        r = c.post(f"/manage/events/{self.event.id}/import/", {"excel": xlsx([("Z1", "Zed", "", "", "", "", 1)])})
        self.assertEqual(r.status_code, 302)
        batch = ImportBatch.objects.latest("id")
        self.assertEqual(c.get(r["Location"]).status_code, 200)
        c.post(f"/manage/events/{self.event.id}/import/{batch.id}/", {})
        self.assertTrue(Member.objects.filter(member_code="Z1").exists())


class ReportTests(TestCase):
    def test_exports_open_in_openpyxl(self):
        from apps.auctions.services import bidding, engine
        from apps.auctions.tests.helpers import open_lot

        event, admin, teams, caps = make_auction(members=6)
        open_lot(event, admin)
        bidding.place_bid(event.id, caps[0], 3)
        engine.confirm_sale(event.id, admin)
        c = Client()
        c.login(username=admin.username, password=PASSWORD)
        for kind in ("full", "summary", "final", "members", "bids", "premium", "unsold", "budget"):
            r = c.get(f"/reports/{event.id}/export/{kind}.xlsx")
            self.assertEqual(r.status_code, 200, kind)
            wb = load_workbook(io.BytesIO(r.content))
            self.assertTrue(wb.sheetnames)
        r = c.get(f"/reports/{event.id}/export/team.xlsx?team={teams[0].id}")
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual(ws.cell(3, 5).value, 3)
        self.assertEqual(c.get(f"/reports/{event.id}/print/full/").status_code, 200)
        self.assertEqual(c.get(f"/results/{event.slug}/").status_code, 200)
