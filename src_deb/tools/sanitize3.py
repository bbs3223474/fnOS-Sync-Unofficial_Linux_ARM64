from pathlib import Path

for path in Path("docs").glob("*.md"):
    text = path.read_text(encoding="utf-8")
    text = text.replace("fnos-sync_", "fnos-sync-unofficial_")
    text = text.replace("fnos-sync-arm64/", "fnos-sync-unofficial-arm64/")
    text = text.replace(".fnos-sync-tmp-", ".fnos-sync-unofficial-tmp-")
    text = text.replace("fnos-sync.service", "fnos-sync-unofficial.service")
    path.write_text(text, encoding="utf-8")
print("package refs updated")
