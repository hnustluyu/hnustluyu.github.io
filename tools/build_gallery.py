"""Build the '剪影' photo category post and Redefine masonry gallery data.

Usage:
    python tools/build_gallery.py

Reads images from source/images/silhouette/ and writes:
    source/_data/masonry.yml     (Redefine masonry page data)
    source/_posts/剪影.md        (category '剪影' photo collection post)
"""
from datetime import datetime
from pathlib import Path
import json
import struct

ROOT = Path(__file__).resolve().parent.parent
PHOTO_DIR = ROOT / "source" / "images" / "silhouette"
DATA_FILE = ROOT / "source" / "_data" / "masonry.yml"
POST_FILE = ROOT / "source" / "_posts" / "剪影.md"
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}

PLACEHOLDER = (
    "把照片放进 `source/images/silhouette/`，然后运行 `.\\bin\\gallery.ps1`，\n"
    "这里会自动更新为本页图集，同时同步到 [剪影相册](/gallery/) 的瀑布流视图。\n"
)


def yq(value: str) -> str:
    """Quote a string safely for YAML (JSON double-quoted strings are valid YAML)."""
    return json.dumps(str(value), ensure_ascii=False)


def image_size(path: Path):
    """Read (width, height) from PNG/JPEG/GIF/WebP headers using stdlib only."""
    try:
        with path.open("rb") as f:
            head = f.read(64)
            if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
                return struct.unpack(">II", head[16:24])
            if head[:6] in (b"GIF87a", b"GIF89a") and len(head) >= 10:
                return struct.unpack("<HH", head[6:10])
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                chunk = head[12:16]
                if chunk == b"VP8X" and len(head) >= 30:
                    w = int.from_bytes(head[24:27], "little") + 1
                    h = int.from_bytes(head[27:30], "little") + 1
                    return w, h
                if chunk == b"VP8 " and len(head) >= 30:
                    w, h = struct.unpack("<HH", head[26:30])
                    return w & 0x3FFF, h & 0x3FFF
                if chunk == b"VP8L" and len(head) >= 25:
                    bits = int.from_bytes(head[21:25], "little")
                    return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    b = f.read(1)
                    if not b:
                        break
                    if b != b"\xff":
                        continue
                    marker = f.read(1)
                    while marker == b"\xff":
                        marker = f.read(1)
                    if not marker:
                        break
                    m = marker[0]
                    if m in (0xD8, 0xD9, 0x01) or 0xD0 <= m <= 0xD7:
                        continue
                    seg = f.read(2)
                    if len(seg) < 2:
                        break
                    length = struct.unpack(">H", seg)[0]
                    if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                        data = f.read(5)
                        if len(data) < 5:
                            break
                        h, w = struct.unpack(">HH", data[1:5])
                        return w, h
                    f.seek(length - 2, 1)
    except Exception:
        pass
    return None, None


def main():
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    POST_FILE.parent.mkdir(parents=True, exist_ok=True)

    photos = sorted(
        (p for p in PHOTO_DIR.iterdir() if p.is_file() and p.suffix.lower() in EXTS),
        key=lambda p: p.name.lower(),
    )

    lines = [
        "# 「剪影」瀑布流相册数据",
        "# 由 tools/build_gallery.py 自动生成，请勿手工编辑",
        "# 把照片放进 source/images/silhouette/ 后运行 .\\bin\\gallery.ps1",
    ]
    body = []

    for p in photos:
        title = p.stem.replace("_", " ").strip() or p.stem
        url = "/images/silhouette/" + p.name.replace(" ", "%20")
        width = height = None
        width, height = image_size(p)

        lines.append("- image: " + yq(url))
        lines.append("  title: " + yq(title))
        lines.append("  description: \"\"")
        if width and height:
            lines.append("  width: %d" % width)
            lines.append("  height: %d" % height)
        body.append("![%s](%s)" % (title, url))

    if not photos:
        lines.append("[]")
    DATA_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Preserve original date/permalink if the post already exists
    created = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    post_date = created
    permalink = "/silhouette/"
    if POST_FILE.exists():
        old = POST_FILE.read_text(encoding="utf-8")
        import re
        m = re.search(r"^date:\s*(.+)$", old, re.M)
        if m:
            post_date = m.group(1).strip()
        m = re.search(r"^permalink:\s*(.+)$", old, re.M)
        if m:
            permalink = m.group(1).strip()

    content = "\n".join([
        "---",
        "title: 剪影",
        "date: " + post_date,
        "updated: " + created,
        "categories: '剪影'",
        "permalink: " + permalink,
        "comments: false",
        "---",
        "",
        ("\n\n".join(body) if body else PLACEHOLDER),
        "",
    ])
    POST_FILE.write_text(content, encoding="utf-8")

    print("photos found: %d" % len(photos))
    print("updated:", DATA_FILE.relative_to(ROOT))
    print("updated:", POST_FILE.relative_to(ROOT))
    for p in photos:
        print("  -", p.name)


if __name__ == "__main__":
    main()
