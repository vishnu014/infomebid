"""
Excel member import + ZIP / multi-file photo matching.

Flow: upload → parse & validate (nothing saved to Member) → preview → commit.
Photos inside an uploaded ZIP are validated and re-encoded straight away into a private
staging folder (outside MEDIA_ROOT) and only attached to members on commit.
"""
import hashlib
import io
import shutil
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from apps.auctions.models import Member
from apps.auctions.services.audit import log as _log


def audit(event, user, action, details=None):
    return _log(event, user, action, details=details)

from ..models import ImportBatch, ImportError
from .images import ALLOWED_EXTENSIONS, ImageRejected, process_image, safe_stem

COLUMNS = ["Member ID", "Full Name", "Photo Filename", "Category", "Skill", "Description", "Base Price"]
ALIASES = {
    "member id": "code", "memberid": "code", "id": "code", "member code": "code", "code": "code",
    "full name": "name", "name": "name", "member name": "name",
    "photo filename": "photo", "photo": "photo", "photo file": "photo", "image": "photo", "filename": "photo",
    "category": "category", "department": "category", "category / department": "category",
    "skill": "skill", "role": "skill", "skill / role": "skill",
    "description": "description", "notes": "description",
    "base price": "base_price", "baseprice": "base_price", "price": "base_price",
    "member number": "number", "number": "number", "no": "number",
}
MAX_ROWS = 2000
MAX_ZIP_ENTRIES = 600
MAX_TOTAL_UNCOMPRESSED = 400 * 1024 * 1024


def staging_root():
    root = Path(getattr(settings, "IMPORT_STAGING_DIR", settings.BASE_DIR / "var" / "import_staging"))
    root.mkdir(parents=True, exist_ok=True)
    return root


# ------------------------------------------------------------------ template
def build_template(example_rows=3):
    wb = Workbook()
    ws = wb.active
    ws.title = "Members"
    ws.append(COLUMNS)
    head_fill = PatternFill("solid", fgColor="1E3A8A")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center")
    samples = [("MEM001", "Aarav Sharma", "MEM001.jpg", "Engineering", "All-rounder", "Left-handed opener", 1),
               ("MEM002", "Diya Nair", "MEM002.jpg", "Design", "Bowler", "Fast bowler", 1),
               ("MEM003", "Kabir Rao", "", "Finance", "Wicket-keeper", "", 1)]
    for row in samples[:example_rows]:
        ws.append(row)
    for col, width in zip("ABCDEFG", (14, 28, 20, 18, 18, 40, 12)):
        ws.column_dimensions[col].width = width
    dv = DataValidation(type="whole", operator="greaterThanOrEqual", formula1="1", allow_blank=True,
                        showErrorMessage=True, error="Base price must be a whole number ≥ 1")
    ws.add_data_validation(dv)
    dv.add("G2:G2000")
    ws.freeze_panes = "A2"
    info = wb.create_sheet("Instructions")
    for line in [
        "TeamBid member import template",
        "",
        "Member ID (required): unique code using letters, digits, - or _ (e.g. MEM001).",
        "Full Name (required).",
        "Photo Filename (optional): file name inside your photo ZIP, e.g. MEM001.jpg.",
        "  If blank, photos named after the Member ID (MEM001.jpg / .png) are matched automatically.",
        "Category, Skill, Description: optional.",
        "Base Price: optional whole number ≥ 1 (defaults to the auction's starting bid).",
        "Delete the sample rows before uploading. Duplicate Member IDs are rejected.",
    ]:
        info.append([line])
    info.column_dimensions["A"].width = 100
    info["A1"].font = Font(bold=True, size=14)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ------------------------------------------------------------------ zip / photos
def extract_photos_from_zip(upload, dest: Path):
    """Safely extract + re-encode images from a ZIP. Returns (photos{lower_name: path}, problems[])."""
    if upload.size > settings.MAX_ZIP_UPLOAD_MB * 1024 * 1024:
        raise ValueError(f"ZIP file is larger than {settings.MAX_ZIP_UPLOAD_MB} MB.")
    photos, problems = {}, []
    dest.mkdir(parents=True, exist_ok=True)
    try:
        zf = zipfile.ZipFile(upload)
    except zipfile.BadZipFile:
        raise ValueError("The uploaded file is not a valid ZIP archive.")
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError(f"ZIP contains too many files (max {MAX_ZIP_ENTRIES}).")
        if sum(i.file_size for i in infos) > MAX_TOTAL_UNCOMPRESSED:
            raise ValueError("ZIP expands to more than the allowed size.")
        for info in infos:
            if info.is_dir():
                continue
            name = PurePosixPath(info.filename.replace("\\", "/")).name  # strip any path → no traversal
            if not name or name.startswith(".") or "__MACOSX" in info.filename:
                continue
            is_symlink = (info.external_attr >> 16) & 0o170000 == 0o120000
            if is_symlink:
                problems.append(f"{name}: symbolic links are not allowed.")
                continue
            if Path(name).suffix.lower() not in ALLOWED_EXTENSIONS:
                problems.append(f"{name}: not an image file – skipped.")
                continue
            if info.file_size > settings.MAX_PHOTO_UPLOAD_MB * 1024 * 1024:
                problems.append(f"{name}: larger than {settings.MAX_PHOTO_UPLOAD_MB} MB – skipped.")
                continue
            try:
                data = zf.read(info)
                processed = process_image(data)
            except (ImageRejected, zipfile.BadZipFile, RuntimeError) as exc:
                problems.append(f"{name}: {exc}")
                continue
            key = name.lower()
            if key in photos:
                problems.append(f"{name}: duplicate file name in ZIP – first one kept.")
                continue
            target = dest / f"{uuid.uuid4().hex}.jpg"
            target.write_bytes(processed)
            photos[key] = str(target)
    return photos, problems


def photo_keys_for_file(filename):
    lower = filename.lower()
    return {lower, Path(lower).stem}


def match_photo(photos: dict, code: str, photo_filename: str):
    """photos: {lower filename: path}. Returns matching key or None."""
    if not photos:
        return None
    by_stem = {}
    for key in photos:
        by_stem.setdefault(Path(key).stem, key)
    if photo_filename:
        pf = photo_filename.strip().lower()
        if pf in photos:
            return pf
        if Path(pf).stem in by_stem:
            return by_stem[Path(pf).stem]
    if code and code.lower() in by_stem:
        return by_stem[code.lower()]
    return None


# ------------------------------------------------------------------ parse
def _clean(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def parse_excel(event, upload, user, zip_upload=None):
    if upload.size > settings.MAX_EXCEL_UPLOAD_MB * 1024 * 1024:
        raise ValueError(f"Excel file is larger than {settings.MAX_EXCEL_UPLOAD_MB} MB.")
    if not upload.name.lower().endswith((".xlsx", ".xlsm")):
        raise ValueError("Please upload an .xlsx Excel file (use the template).")
    raw = upload.read()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        raise ValueError("Could not read the Excel file. Is it a valid .xlsx workbook?")
    ws = wb["Members"] if "Members" in wb.sheetnames else wb.worksheets[0]
    rows_iter = ws.iter_rows(values_only=True)
    try:
        header = next(rows_iter)
    except StopIteration:
        raise ValueError("The worksheet is empty.")
    mapping = {}
    for idx, h in enumerate(header or []):
        key = ALIASES.get(_clean(h).lower())
        if key and key not in mapping:
            mapping[key] = idx
    missing = [c for c, k in (("Member ID", "code"), ("Full Name", "name")) if k not in mapping]
    if missing:
        raise ValueError(f"Missing required column(s): {', '.join(missing)}. Use the downloadable template.")

    batch = ImportBatch.objects.create(event=event, kind=ImportBatch.Kind.EXCEL, original_filename=upload.name[:255],
                                       file_sha256=digest, uploaded_by=user)
    staged, zip_problems = {}, []
    if zip_upload:
        stage = staging_root() / f"batch_{batch.pk}_{uuid.uuid4().hex[:8]}"
        batch.staging_dir = str(stage)
        try:
            staged, zip_problems = extract_photos_from_zip(zip_upload, stage)
        except ValueError as exc:
            zip_problems = [str(exc)]

    existing_codes = {c.lower() for c in Member.objects.filter(event=event).values_list("member_code", flat=True)}
    existing_with_photo = {c.lower() for c in Member.objects.filter(event=event).exclude(photo="")
                           .values_list("member_code", flat=True)}
    seen, rows, errors = {}, [], []
    default_price = event.min_price
    for n, values in enumerate(rows_iter, start=2):
        if n - 1 > MAX_ROWS:
            errors.append(ImportError(batch=batch, row_number=n, message=f"More than {MAX_ROWS} rows – rest ignored."))
            break
        get = lambda k: _clean(values[mapping[k]]) if k in mapping and mapping[k] < len(values) else ""  # noqa: E731
        if not any(_clean(v) for v in values or []):
            continue
        row = {"row": n, "code": get("code"), "name": get("name"), "photo_filename": get("photo"),
               "category": get("category")[:80], "skill": get("skill")[:80], "description": get("description")[:2000],
               "base_price": default_price, "number": None, "errors": [], "warnings": [], "photo_key": None}
        code = row["code"]
        if not code:
            row["errors"].append(("Member ID", "Member ID is required."))
        elif len(code) > 32 or not all(c.isalnum() or c in "-_" for c in code):
            row["errors"].append(("Member ID", "Use up to 32 letters, digits, - or _."))
        elif code.lower() in seen:
            row["errors"].append(("Member ID", f"Duplicate of row {seen[code.lower()]} in this file."))
        elif code.lower() in existing_codes:
            row["errors"].append(("Member ID", "Already exists in this auction (duplicate import)."))
        if code:
            seen.setdefault(code.lower(), n)
        if not row["name"]:
            row["errors"].append(("Full Name", "Full name is required."))
        elif len(row["name"]) > 120:
            row["errors"].append(("Full Name", "Name is longer than 120 characters."))
        price = get("base_price")
        if price:
            try:
                p = int(float(price))
                if p < 1 or float(price) != p:
                    raise ValueError
                row["base_price"] = p
            except ValueError:
                row["errors"].append(("Base Price", "Base price must be a whole number ≥ 1."))
        num = get("number")
        if num:
            try:
                row["number"] = int(float(num))
            except ValueError:
                row["warnings"].append(("Member Number", "Ignored non-numeric member number."))
        if row["photo_filename"] and Path(row["photo_filename"]).suffix.lower() not in ALLOWED_EXTENSIONS | {""}:
            row["warnings"].append(("Photo Filename", "Unusual photo extension."))
        row["photo_key"] = match_photo(staged, code, row["photo_filename"])
        if not row["photo_key"] and code.lower() not in existing_with_photo:
            row["warnings"].append(("Photo", "No matching photo – a default avatar will be used until one is "
                                             "uploaded."))
        rows.append(row)
        for field, msg in row["errors"]:
            errors.append(ImportError(batch=batch, row_number=n, field=field, message=msg))
        for field, msg in row["warnings"]:
            errors.append(ImportError(batch=batch, row_number=n, field=field, level="warning", message=msg))

    for msg in zip_problems:
        errors.append(ImportError(batch=batch, field="ZIP", level="warning", message=msg[:255]))
    previous = ImportBatch.objects.filter(event=event, file_sha256=digest, status=ImportBatch.Status.COMMITTED) \
        .exclude(pk=batch.pk).first()
    if previous:
        errors.append(ImportError(batch=batch, field="File", level="warning",
                                  message=f"This exact file was already imported on "
                                          f"{timezone.localtime(previous.committed_at):%d %b %Y %H:%M}."))
    ImportError.objects.bulk_create(errors)
    used_keys = {r["photo_key"] for r in rows if r["photo_key"]}
    unused = sorted(set(staged) - used_keys)
    batch.rows = rows
    batch.total_rows = len(rows)
    batch.invalid_rows = sum(1 for r in rows if r["errors"])
    batch.valid_rows = batch.total_rows - batch.invalid_rows
    batch.photos_matched = len(used_keys)
    batch.summary = {"photos_in_zip": len(staged), "unused_photos": unused[:100], "staged": staged,
                     "zip_problems": len(zip_problems), "duplicate_file": bool(previous)}
    batch.save()
    audit(event, user, "import.preview", {"batch": batch.pk, "rows": batch.total_rows, "valid": batch.valid_rows})
    return batch


# ------------------------------------------------------------------ commit
def commit(batch: ImportBatch, user):
    if batch.status != ImportBatch.Status.PREVIEW:
        raise ValueError("This import has already been processed.")
    event = batch.event
    staged = batch.summary.get("staged", {})
    created = 0
    skipped = []
    with transaction.atomic():
        batch = ImportBatch.objects.select_for_update().get(pk=batch.pk)
        if batch.status != ImportBatch.Status.PREVIEW:
            raise ValueError("This import has already been processed.")
        existing = {c.lower() for c in Member.objects.filter(event=event).values_list("member_code", flat=True)}
        next_number = (Member.objects.filter(event=event).order_by("-member_number")
                       .values_list("member_number", flat=True).first() or 0)
        for row in batch.rows:
            if row["errors"]:
                continue
            if row["code"].lower() in existing:  # appeared since preview
                skipped.append(row["code"])
                continue
            next_number += 1
            m = Member(event=event, member_code=row["code"], full_name=row["name"],
                       photo_filename=row["photo_filename"][:200], category=row["category"], skill=row["skill"],
                       description=row["description"], base_price=row["base_price"],
                       member_number=row["number"] or next_number)
            path = staged.get(row["photo_key"]) if row["photo_key"] else None
            if path and Path(path).exists():
                m.photo.save(f"{safe_stem(row['code'])}.jpg", ContentFile(Path(path).read_bytes()), save=False)
            m.save()
            existing.add(row["code"].lower())
            created += 1
        batch.status = ImportBatch.Status.COMMITTED
        batch.imported_rows = created
        batch.committed_at = timezone.now()
        batch.summary = {**batch.summary, "skipped_on_commit": skipped}
        batch.save()
        audit(event, user, "import.commit", {"batch": batch.pk, "created": created, "skipped": skipped})
    cleanup(batch)
    return created, skipped


def discard(batch, user):
    batch.status = ImportBatch.Status.DISCARDED
    batch.save(update_fields=["status"])
    cleanup(batch)
    audit(batch.event, user, "import.discard", {"batch": batch.pk})


def cleanup(batch):
    if batch.staging_dir:
        path = Path(batch.staging_dir)
        if path.is_relative_to(staging_root()) and path.exists():
            shutil.rmtree(path, ignore_errors=True)


# ------------------------------------------------------------------ bulk photos for existing members
def bulk_photos(event, user, files=None, zip_upload=None, overwrite=True):
    batch = ImportBatch.objects.create(event=event, kind=ImportBatch.Kind.PHOTOS, uploaded_by=user,
                                       original_filename=(zip_upload.name if zip_upload else f"{len(files or [])} "
                                                                                             f"files")[:255])
    stage = staging_root() / f"photos_{batch.pk}_{uuid.uuid4().hex[:8]}"
    batch.staging_dir = str(stage)
    problems = []
    photos = {}
    if zip_upload:
        try:
            photos, problems = extract_photos_from_zip(zip_upload, stage)
        except ValueError as exc:
            problems.append(str(exc))
    stage.mkdir(parents=True, exist_ok=True)
    for f in files or []:
        name = PurePosixPath(f.name.replace("\\", "/")).name
        if Path(name).suffix.lower() not in ALLOWED_EXTENSIONS:
            problems.append(f"{name}: not an image – skipped.")
            continue
        try:
            if f.size > settings.MAX_PHOTO_UPLOAD_MB * 1024 * 1024:
                raise ImageRejected(f"larger than {settings.MAX_PHOTO_UPLOAD_MB} MB")
            data = process_image(f.read())
        except ImageRejected as exc:
            problems.append(f"{name}: {exc}")
            continue
        target = stage / f"{uuid.uuid4().hex}.jpg"
        target.write_bytes(data)
        photos.setdefault(name.lower(), str(target))

    matched, used = [], set()
    members = list(Member.objects.filter(event=event))
    for m in members:
        if m.photo and not overwrite:
            continue
        key = match_photo(photos, m.member_code, m.photo_filename)
        if key:
            if m.photo:
                m.photo.delete(save=False)
            m.photo.save(f"{safe_stem(m.member_code)}.jpg", ContentFile(Path(photos[key]).read_bytes()), save=True)
            matched.append({"code": m.member_code, "name": m.full_name, "file": key})
            used.add(key)
    unmatched = sorted(set(photos) - used)
    still_missing = [m.member_code for m in Member.objects.filter(event=event, photo="")]
    for msg in problems:
        ImportError.objects.create(batch=batch, field="Photo", level="warning", message=msg[:255])
    for name in unmatched:
        ImportError.objects.create(batch=batch, field="Photo", level="warning",
                                   message=f"{name}: no member with this Member ID / Photo Filename."[:255])
    batch.status = ImportBatch.Status.COMMITTED
    batch.photos_matched = len(matched)
    batch.total_rows = len(photos)
    batch.committed_at = timezone.now()
    batch.summary = {"matched": matched, "unmatched": unmatched, "problems": problems, "still_missing": still_missing}
    batch.save()
    cleanup(batch)
    audit(event, user, "photos.bulk_upload", {"batch": batch.pk, "matched": len(matched), "unmatched": len(unmatched)})
    return batch
