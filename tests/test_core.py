from pathlib import Path

from app.db import connect, upsert_lead, get_lead, set_status, set_note, top_leads, create_batch, get_batch
from app.extract import extract_contacts, detect_niche
from app.scoring import design_score, business_score, lead_score


def test_extract_and_scoring():
    html = '''<html><head><title>Старый завод</title></head><body bgcolor="#fff"><center>
    <font size="2">ООО «Завод Тест»</font><table><tr><td>Производство оборудования</td></tr></table>
    <table></table><table></table><table></table><table></table>
    Телефон +7 (999) 123-45-67, email sales@test-zavod.ru. Стоимость. Заказать. ИНН 123.
    © 2017</center></body></html>'''
    contacts = extract_contacts(html)
    assert "+79991234567" in contacts["phones"]
    assert "sales@test-zavod.ru" in contacts["emails"]
    d, _, _ = design_score(html, "http://test-zavod.ru")
    b, _, _ = business_score(html, contacts, ["http://test-zavod.ru/contacts"])
    assert d >= 30
    assert b >= 50
    assert lead_score(d, b, True) >= 40
    assert detect_niche(html) == "производство"


def test_db_preserves_crm_and_batch(tmp_path: Path):
    con = connect(tmp_path / "x.sqlite3")
    lead = {
        "domain": "old.ru", "final_url": "https://old.ru", "design_score": 70, "business_score": 80,
        "lead_score": 79, "rank_score": 79, "phones": ["+79990000000"], "emails": ["a@old.ru"],
        "reasons": ["old"], "features": {"phone_count": 1, "design_score": 70}, "error": None,
    }
    upsert_lead(con, lead, run_id=1)
    row = get_lead(con, "old.ru")
    assert row and row["status"] == "new"
    set_status(con, row["id"], "work")
    set_note(con, row["id"], "call tomorrow")
    lead["lead_score"] = 82; lead["rank_score"] = 82
    upsert_lead(con, lead, run_id=2)
    row2 = get_lead(con, "old.ru")
    assert row2["status"] == "work"
    assert row2["note"] == "call tomorrow"
    rows = top_leads(con, 10, 0, status="all")
    bid = create_batch(con, rows, "test", 0)
    batch = get_batch(con, bid)
    assert len(batch) == 1 and batch[0]["domain"] == "old.ru"


def test_dedup_keeps_highest_rank(tmp_path: Path):
    con = connect(tmp_path / "d.sqlite3")
    upsert_lead(con, {"domain":"a.ru","lead_score":60,"rank_score":60,"phones":["+79990000001"],"features":{},"error":None})
    upsert_lead(con, {"domain":"b.ru","lead_score":80,"rank_score":80,"phones":["+79990000001"],"features":{},"error":None})
    a=get_lead(con,"a.ru"); b=get_lead(con,"b.ru")
    assert b["duplicate_of"] is None
    assert a["duplicate_of"] == "b.ru"


def test_learning_updates_rank(tmp_path: Path):
    from app.learning import train_and_apply
    con = connect(tmp_path / "m.sqlite3")
    for i in range(6):
        upsert_lead(con, {"domain":f"good{i}.ru","lead_score":70,"rank_score":70,"design_score":70,"business_score":80,
                          "phones":[f"+7999100000{i}"],"features":{"phone_count":1,"has_legal_entity":True,"design_score":70,"business_score":80},"error":None})
        row=get_lead(con,f"good{i}.ru"); set_status(con,row["id"],"work")
    for i in range(6):
        upsert_lead(con, {"domain":f"bad{i}.ru","lead_score":70,"rank_score":70,"design_score":70,"business_score":30,
                          "phones":[],"features":{"phone_count":0,"has_legal_entity":False,"design_score":70,"business_score":30},"error":None})
        row=get_lead(con,f"bad{i}.ru"); set_status(con,row["id"],"rejected")
    result=train_and_apply(con)
    assert result["trained"] is True
    assert get_lead(con,"good0.ru")["model_score"] is not None


def test_persistent_cursor_survives_pool_append(tmp_path: Path):
    from app.scanner import iter_domains_from_offset, _save_cursor, _load_cursor

    pool = tmp_path / "domains_ru.txt"
    pool.write_text("a.ru\nb.ru\nc.ru\n", encoding="utf-8")
    rows = list(iter_domains_from_offset(pool, 0))
    assert [d for d, _ in rows] == ["a.ru", "b.ru", "c.ru"]

    second_offset = rows[1][1]
    _save_cursor(pool, second_offset, "b.ru")
    offset, restored = _load_cursor(pool)
    assert restored is True
    assert offset == second_offset

    # Growing the pool must not reset the saved cursor.
    with pool.open("a", encoding="utf-8") as fh:
        fh.write("d.ru\ne.ru\n")
    offset2, restored2 = _load_cursor(pool)
    assert restored2 is True
    assert offset2 == second_offset
    rest = [d for d, _ in iter_domains_from_offset(pool, offset2)]
    assert rest == ["c.ru", "d.ru", "e.ru"]


def test_https_probe_order():
    import inspect
    from app.scanner import fetch_first

    src = inspect.getsource(fetch_first)
    first_https = src.find('https = f"https://{domain}/"')
    insecure_https = src.find('_request(insecure, https)')
    http_fallback = src.find('_request(secure, f"http://{domain}/")')
    assert -1 not in (first_https, insecure_https, http_fallback)
    assert first_https < insecure_https < http_fallback


def test_bootstrap_cursor_from_existing_db(tmp_path: Path):
    from app.scanner import _bootstrap_cursor_from_db, iter_domains_from_offset

    pool = tmp_path / "domains_ru.txt"
    pool.write_text("a.ru\nb.ru\nc.ru\nd.ru\n", encoding="utf-8")
    con = connect(tmp_path / "bootstrap.sqlite3")
    for domain in ("a.ru", "b.ru"):
        upsert_lead(con, {"domain": domain, "lead_score": 0, "rank_score": 0, "features": {}, "error": "old"})

    offset, last_domain, skipped = _bootstrap_cursor_from_db(con, pool)
    assert skipped == 2
    assert last_domain == "b.ru"
    rest = [d for d, _ in iter_domains_from_offset(pool, offset)]
    assert rest == ["c.ru", "d.ru"]


def test_priority_domain_name_quality():
    from app.commoncrawl_domains import domain_name_quality
    good, _ = domain_name_quality("stroyservis.ru", 3)
    bad_numeric, _ = domain_name_quality("000001234567.ru", 1)
    bad_hosts, _ = domain_name_quality("platform.ru", 5000)
    assert good >= 80
    assert bad_numeric < 58
    assert bad_hosts < 58


def test_parse_commoncrawl_rank_row():
    from app.commoncrawl_domains import _parse_rank_line
    row = _parse_rank_line("25001\t1.23E7\t30000\t1.2E-5\tru.stroyservis\t3")
    assert row is not None
    assert row[0] == 25001
    assert row[4] == "ru.stroyservis"
    assert row[5] == 3


def test_manual_cancel_keeps_safe_cursor_and_partial_batch(tmp_path: Path):
    import asyncio
    from dataclasses import replace
    import app.scanner as scanner
    from app.db import connect as real_connect, get_batch

    pool = tmp_path / "cancel_pool.txt"
    pool.write_text("".join(f"site{i}.ru\n" for i in range(10)), encoding="utf-8")
    db = tmp_path / "cancel.sqlite3"
    exports = tmp_path / "exports"
    exports.mkdir()

    old_settings = scanner.settings
    old_connect = scanner.connect
    old_analyze = scanner.analyze_domain
    scanner.settings = replace(
        old_settings,
        concurrency=2,
        batch_min_score=55,
        batch_size=50,
        exports_dir=exports,
        db_path=db,
        skip_already_scanned=True,
    )
    scanner.connect = lambda: real_connect(db)

    started = 0

    async def fake_analyze(domain, secure, insecure, renderer, ps_budget, vision_budget):
        nonlocal started
        started += 1
        await asyncio.sleep(0.12)
        idx = int(domain.removeprefix("site").removesuffix(".ru"))
        return {
            "domain": domain,
            "final_url": "https://" + domain,
            "design_score": 70,
            "business_score": 80,
            "lead_score": 75,
            "rank_score": 75,
            "phones": [f"+7999000{idx:04d}"],
            "features": {},
            "reasons": ["test"],
            "error": None,
        }

    scanner.analyze_domain = fake_analyze

    async def scenario():
        cancel = asyncio.Event()
        task = asyncio.create_task(
            scanner.run_scan(pool, 10, no_render=True, cancel_event=cancel)
        )
        await asyncio.sleep(0.05)
        cancel.set()
        return await task

    try:
        result = asyncio.run(scenario())
        assert result["cancelled"] is True
        assert result["done"] == 2
        assert result["cancelled_pending"] == 8
        assert result["batch_id"] is not None

        offset, restored = scanner._load_cursor(pool)
        assert restored is True
        remaining = [d for d, _ in scanner.iter_domains_from_offset(pool, offset)]
        assert remaining[0] == "site2.ru"
        assert len(remaining) == 8

        con = real_connect(db)
        rows = get_batch(con, result["batch_id"])
        con.close()
        assert len(rows) == 2
    finally:
        scanner.settings = old_settings
        scanner.connect = old_connect
        scanner.analyze_domain = old_analyze


def test_commoncrawl_cancel_does_not_shrink_existing_pool(tmp_path: Path):
    import gzip
    import threading
    from app.commoncrawl_domains import extract_ru_priority

    output = tmp_path / "priority.txt"
    output.write_text("keep1.ru\nkeep2.ru\n", encoding="utf-8")
    source = tmp_path / "ranks.txt.gz"
    with gzip.open(source, "wt", encoding="utf-8") as gz:
        gz.write("100001\t1.0\t100001\t0.1\tru.newsite\t2\n")

    stop = threading.Event()
    stop.set()
    result = extract_ru_priority(
        output,
        limit=10,
        url=source.as_uri(),
        force=False,
        cancel_event=stop,
    )
    assert result == 2
    assert output.read_text(encoding="utf-8").splitlines() == ["keep1.ru", "keep2.ru"]


def test_site_slug_removes_ru_and_windows_bad_chars():
    from app.naming import site_slug
    assert site_slug("example.ru") == "example"
    assert site_slug("www.my-site.ru") == "my-site"
    assert site_slug("https://sub.example.ru/path") == "sub_example"
    assert ".ru" not in site_slug("example.ru")
    assert all(ch not in site_slug('bad:name?.ru') for ch in '<>:"/\\|?*')


def test_unseen_only_never_repeats_old_batch(tmp_path: Path):
    con = connect(tmp_path / "unseen.sqlite3")
    for i, score in enumerate((91, 82, 73), start=1):
        upsert_lead(con, {
            "domain": f"lead{i}.ru", "final_url": f"https://lead{i}.ru", "lead_score": score,
            "rank_score": score, "phones": [f"+7999000000{i}"], "features": {}, "error": None,
        })
    first = top_leads(con, 2, 0, status="new", unseen_only=True)
    assert [r["domain"] for r in first] == ["lead1.ru", "lead2.ru"]
    create_batch(con, first, "first", 0)
    # Even a later rescan must not make an already-shown domain "new" again.
    upsert_lead(con, {
        "domain": "lead1.ru", "final_url": "https://lead1.ru", "lead_score": 95, "rank_score": 95,
        "phones": ["+79990000001"], "features": {}, "error": None,
    }, run_id=2)
    second = top_leads(con, 10, 0, status="new", unseen_only=True)
    assert [r["domain"] for r in second] == ["lead3.ru"]


def test_excel_has_crm_dropdown_and_no_fragile_table(tmp_path: Path):
    import zipfile
    from xml.etree import ElementTree as ET

    from app.exporter import export_xlsx

    con = connect(tmp_path / "excel.sqlite3")
    upsert_lead(con, {
        "domain": "crm.ru", "final_url": "https://crm.ru", "lead_score": 88, "rank_score": 88,
        "design_score": 90, "business_score": 80, "phones": ["+79990000000"],
        "features": {}, "reasons": ["старый дизайн"], "error": None,
    })
    row = get_lead(con, "crm.ru")
    set_status(con, row["id"], "called")
    row = get_lead(con, "crm.ru")
    out = export_xlsx([row], tmp_path / "crm.xlsx")

    # Raw OOXML is the source of truth for Microsoft Excel compatibility.
    # v2.6 was repaired by desktop Excel specifically because of xl/tables/table1.xml,
    # so v2.7 deliberately has no OOXML Table at all.
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        assert not any(name.startswith("xl/tables/") for name in names)
        xml = zf.read("xl/worksheets/sheet1.xml")

    root = ET.fromstring(xml)
    ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

    # Ordinary worksheet AutoFilter remains and is enough for header filter arrows.
    auto_filter = root.find("x:autoFilter", ns)
    assert auto_filter is not None
    assert auto_filter.attrib.get("ref") == "A1:AD2"

    # Every lead status cell is backed by a real list Data Validation.
    dvs = root.find("x:dataValidations", ns)
    assert dvs is not None
    dv = dvs.find("x:dataValidation", ns)
    assert dv is not None
    assert dv.attrib.get("type") == "list"
    assert "C2" in dv.attrib.get("sqref", "")
    formula = dv.find("x:formula1", ns)
    assert formula is not None
    assert formula.text == "=$AF$2:$AF$13"

    # Status source is hidden on the same sheet, so locale and cross-sheet repair
    # cannot remove the dropdown.
    cols = root.find("x:cols", ns)
    assert cols is not None
    af_hidden = False
    for col in cols.findall("x:col", ns):
        if col.attrib.get("min") == "32" and col.attrib.get("max") == "32":
            af_hidden = col.attrib.get("hidden") in ("1", "true")
    assert af_hidden

    # Current human-readable status remains in the workbook. Read decoded XML
    # text so numeric character entities used by openpyxl do not fool the test.
    decoded_text = " ".join((node.text or "") for node in root.iter())
    assert "Позвонил" in decoded_text
    assert "▾" in decoded_text


def test_tourism_concept_copy_is_short_and_actionable():
    from app.concept import _copy_for

    class R(dict):
        __getattr__ = dict.__getitem__

    row = R({
        "domain": "travel.ru", "company": "", "title": "Турагентство выгодных путешествий",
        "h1": "Путевки в Тайланд от нашего турагентства. В нашем турагентстве Вы можете приобрести путевки в тайланд по очень выгодной цене.",
        "description": "Туры в Египет и Эмираты", "niche": "туризм/отели", "city": "Москва",
    })
    copy = _copy_for(row)
    assert "Таиланд" in copy["headline"]
    assert len(copy["headline"]) < 80
    assert copy["primary"] == "Подобрать тур"
    assert "Москва" not in copy["headline"] or len(copy["headline"]) < 80
