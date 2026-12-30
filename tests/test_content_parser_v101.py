"""v1.0.1: content-based parsing of Antony's pasted table and common variants."""
from dwarf3.catalog import get_catalog
from dwarf3.parser import parse_user_request

T = "\t"


def _parse(text):
    return parse_user_request(
        text, night_date_str="2026-12-30", tz_name="Asia/Kolkata", lat_deg=9.571, lon_deg=76.776,
        window_start_s=0, window_end_s=0, catalog=get_catalog(), mount_mode="eq",
    )


def _paste(sep, shutter="15 s"):
    rows = [
        ["Target", "Filter", "Shutter", "Gain", "Frames"],
        [":35–8:30 pm", "Andromeda", "Astro", shutter, "60", "190"],
        ["8:35–9:10 pm", "Orion", "Astro", shutter, "60", "120"],
        ["9:15–11:10 pm", "Christmas Tree", "Duo-Band", shutter, "80", "400"],
        ["11:15 pm–12:45 am", "Pleiades", "Astro", shutter, "60", "315"],
        ["1:10–3:25 am", "Christmas Tree again", "Duo-Band", shutter, "80", "475"],
    ]
    return "\n".join(sep.join(r) for r in rows)


def _assert_antony(res):
    tasks = res["tasks"]
    assert res["mode"] == "table_schedule"
    assert len(tasks) == 5
    r1 = tasks[0]
    assert r1["push_blocked"] is True
    assert "Start time ':35' is missing its hour — please edit" in r1["warnings"]
    assert r1["start_time"] != "11:00"
    assert r1["designation"] == "M 31"
    got = [(t["designation"], t["start_time"], t["end_time"], t["filter"], t["shutter_index"], t["gain"], t["frames"]) for t in tasks[1:]]
    assert got == [
        ("M 42", "20:35", "21:10", "Astro Filter", 156, "60", 120),
        ("NGC 2264", "21:15", "23:10", "Duo-Band Filter", 156, "80", 400),
        ("M 45", "23:15", "00:45", "Astro Filter", 156, "60", 315),
        ("NGC 2264", "01:10", "03:25", "Duo-Band Filter", 156, "80", 475),
    ]
    assert tasks[4]["date"] == "2026-12-31"
    assert all(not t["push_blocked"] for t in tasks[1:])


def test_antony_exact_paste_tabs():
    _assert_antony(_parse(_paste(T)))


def test_antony_paste_with_time_header():
    _assert_antony(_parse(_paste(T).replace("Target" + T + "Filter", "Time" + T + "Target" + T + "Filter", 1)))


def test_antony_paste_pipes():
    lines = ["| " + ln.replace(" | ", " | ") + " |" for ln in _paste(" | ").splitlines()]
    lines.insert(1, "|---|---|---|---|---|")
    _assert_antony(_parse("\n".join(lines)))


def test_antony_paste_15s():
    _assert_antony(_parse(_paste(T, "15s")))


def test_antony_paste_single_spaces():
    _assert_antony(_parse(_paste(" ")))


def test_free_sentence():
    tasks = _parse("Christmas tree 9 to 11 pm duo band 60s gain 80 then Pleiades till 1am")["tasks"]
    assert [(t["designation"], t["start_time"], t["end_time"]) for t in tasks] == [
        ("NGC 2264", "21:00", "23:00"), ("M 45", "23:00", "01:00")]


def test_header_order_differs():
    t = _parse(T.join(["Frames", "Gain", "Target", "Time", "Shutter", "Filter"]) + "\n" + T.join(["120", "60", "Orion", "8:35–9:10 pm", "15 s", "Astro"]))["tasks"][0]
    assert (t["designation"], t["gain"], t["frames"]) == ("M 42", "60", 120)
