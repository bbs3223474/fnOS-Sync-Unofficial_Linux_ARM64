from pathlib import Path

REPLACEMENTS = {
    "ctz.jjnas.top": "nas.example.com",
    "47.76.195.190": "203.0.113.10",
    "240e:350:6f26:e00:c8fe:a1ca:bdf6:4471": "2001:db8::10",
    "/团队文件-历年会议照片": "/团队文件-示例",
    "历年会议照片": "示例目录",
    "/vol1/@team/": "/vol1/示例共享/",
    "/vol1/@team": "/vol1/示例共享",
    "_fnos_sync_probe_20261207-162734": "_fnos_sync_probe_<时间戳>",
    "_fnos_sync_test_20261207-162756": "_fnos_sync_test_<时间戳>",
    "![真机连接](images/real-nas.png)\n": "",
    "![真机连接](images/real-nas.png)": "",
}

for path in Path("docs").glob("*.md"):
    text = path.read_text(encoding="utf-8")
    original = text
    for old, new in REPLACEMENTS.items():
        text = text.replace(old, new)
    if text != original:
        path.write_text(text, encoding="utf-8")
        print("sanitized", path)
