import re
from pathlib import Path

extra = {
    "bbs****474": "<测试账号>",
    "微信图片_20260805115932.jpg": "sample-image.jpg",
    "20220418长滩镇学习传达《河南郑州“7.20”特大暴雨灾害调查报告》": "长中文目录示例",
    "sync-checksum-service（只读 MD5 索引）": "syncchecksum（只读 MD5 索引）",
    "见页首截图": "见项目截图",
}

for path in Path("docs").glob("*.md"):
    text = path.read_text(encoding="utf-8")
    for old, new in extra.items():
        text = text.replace(old, new)

    # 命令统一到新包名，保护已有新名称与 fpk 名称
    text = text.replace("fnos-sync-unofficial", "__KEEP__")
    text = text.replace("fnos-sync-agent", "__AGENT__")
    text = text.replace("fnos-sync-gui", "fnos-sync-unofficial-gui")
    text = text.replace("fnos-sync.service", "fnos-sync-unofficial.service")
    text = text.replace("fnos-sync ", "fnos-sync-unofficial ")
    text = re.sub(r"fnos-sync(?![-\w])", "fnos-sync-unofficial", text)
    text = text.replace("__KEEP__", "fnos-sync-unofficial").replace("__AGENT__", "fnos-sync-agent")
    path.write_text(text, encoding="utf-8")
print("sanitized")
