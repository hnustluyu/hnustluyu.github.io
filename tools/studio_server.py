#!/usr/bin/env python3
"""西倉写作台 · 本地图形界面后端（零第三方依赖，仅绑定 127.0.0.1）。

双击根目录的「写日记.bat」即可启动，浏览器自动打开写作台。
所有写文件/发布操作都在本机完成，不向外网暴露服务。
"""
import base64
import hashlib
import json
import mimetypes
import os
import re
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
POSTS_DIR = ROOT / "source" / "_posts"
IMAGES_DIR = ROOT / "source" / "images"
SILHOUETTE_DIR = IMAGES_DIR / "silhouette"
POST_IMAGES_DIR = IMAGES_DIR / "posts"
TRASH_DIR = ROOT / "_work" / "studio-trash"
PUBLISHED_FILE = ROOT / "_work" / "studio-published.json"
UI_FILE = Path(__file__).resolve().parent / "studio_ui.html"
BUILD_GALLERY = ROOT / "tools" / "build_gallery.py"
PUBLISH_PS1 = ROOT / "bin" / "publish.ps1"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
CATEGORIES = ["随笔", "剪影", "扯淡"]
MAX_UPLOAD = 40 * 1024 * 1024  # 40MB per image

publish_state = {"running": False, "logs": [], "last_result": None}
log_lock = threading.Lock()
published_state = {"published_at": "", "posts": {}, "silhouette": {}, "gallery": ""}


ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def log(msg: str):
    msg = ANSI_RE.sub("", msg).rstrip("\r")
    with log_lock:
        publish_state["logs"].append(msg)
        if len(publish_state["logs"]) > 300:
            publish_state["logs"] = publish_state["logs"][-300:]


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def current_snapshot() -> dict:
    """当前工作区内容指纹，用于判断是否已有发布后的新改动。"""
    posts = {}
    for p in POSTS_DIR.glob("*.md"):
        if p.name == "剪影.md":
            continue
        posts[p.relative_to(ROOT).as_posix()] = file_hash(p)
    silhouette = {}
    if SILHOUETTE_DIR.exists():
        for p in SILHOUETTE_DIR.iterdir():
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
                silhouette[p.name] = f"{p.stat().st_size}-{int(p.stat().st_mtime)}"
    gallery = ""
    gallery_post = POSTS_DIR / "剪影.md"
    if gallery_post.exists():
        gallery = file_hash(gallery_post)
    return {"posts": posts, "silhouette": silhouette, "gallery": gallery}


def load_published():
    """读取已发布快照；首次运行时以当前工作区作为基线。"""
    global published_state
    if PUBLISHED_FILE.exists():
        try:
            data = json.loads(PUBLISHED_FILE.read_text(encoding="utf-8"))
            if isinstance(data.get("posts"), dict):
                published_state = data
                return
        except Exception:
            pass
    snap = current_snapshot()
    snap["published_at"] = ""
    published_state = snap
    save_published(snap)


def save_published(snap: dict):
    PUBLISHED_FILE.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "published_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "posts": snap["posts"],
        "silhouette": snap["silhouette"],
        "gallery": snap["gallery"],
    }
    tmp = PUBLISHED_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(PUBLISHED_FILE)
    global published_state
    published_state = data


def pending_items() -> dict:
    """返回当前尚未发布的文章与照片变动。"""
    cur = current_snapshot()
    posts = []
    for rel, h in cur["posts"].items():
        if published_state["posts"].get(rel) != h:
            posts.append("new" if rel not in published_state["posts"] else "updated")
    for rel in published_state["posts"]:
        if rel not in cur["posts"]:
            posts.append("deleted")
    photos = 0
    for name, h in cur["silhouette"].items():
        if published_state["silhouette"].get(name) != h:
            photos += 1
    for name in published_state["silhouette"]:
        if name not in cur["silhouette"]:
            photos += 1
    return {"posts": posts, "photos": photos, "total": len(posts) + photos}


def safe_name(name: str, default: str = "image") -> str:
    name = Path(name).name
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip()
    return name or default


def unique_path(directory: Path, filename: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    p = directory / filename
    if not p.exists():
        return p
    stem, ext = Path(filename).stem, Path(filename).suffix
    i = 1
    while True:
        p = directory / f"{stem}_{i}{ext}"
        if not p.exists():
            return p
        i += 1


def yaml_single(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def normalize_body(content: str) -> str:
    """去掉正文行首 4 个以上空格，避免被 Markdown 误判为代码块（保留围栏内代码）。"""
    out, in_fence = [], False
    for line in content.splitlines():
        if re.match(r"^\s*```", line):
            in_fence = not in_fence
            out.append(line)
            continue
        if not in_fence and re.match(r"^ {4,}\S", line):
            line = line.lstrip(" ")
        out.append(line)
    return "\n".join(out)


def parse_post(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    meta, content = {}, text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            header, content = parts[1], parts[2].lstrip("\n")
            for line in header.splitlines():
                m = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
                if m:
                    key, val = m.group(1), m.group(2).strip()
                    if val.startswith("'") and val.endswith("'"):
                        val = val[1:-1].replace("''", "'")
                    elif val.startswith('"') and val.endswith('"'):
                        try:
                            val = json.loads(val)
                        except Exception:
                            val = val[1:-1]
                    elif val.startswith("[") and val.endswith("]"):
                        val = [x.strip().strip("'\"") for x in val[1:-1].split(",") if x.strip()]
                    meta[key] = val
    tags = meta.get("tags", [])
    if isinstance(tags, str):
        tags = [tags]
    return {
        "path": str(path.relative_to(ROOT)).replace("\\", "/"),
        "filename": path.name,
        "title": meta.get("title", path.stem),
        "date": meta.get("date", ""),
        "updated": meta.get("updated", ""),
        "category": meta.get("categories", "随笔"),
        "tags": tags,
        "permalink": meta.get("permalink", ""),
        "origin": meta.get("origin", ""),
        "content": content,
    }


def list_posts() -> list:
    items = []
    for p in POSTS_DIR.glob("*.md"):
        if p.name == "剪影.md":
            continue
        try:
            d = parse_post(p)
            items.append({k: v for k, v in d.items() if k != "content"})
        except Exception:
            pass
    items.sort(key=lambda x: x["date"], reverse=True)
    return items


def list_silhouette() -> list:
    items = []
    for p in sorted(SILHOUETTE_DIR.iterdir(), key=lambda x: x.name.lower()):
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
            items.append({
                "name": p.name,
                "url": "/images/silhouette/" + p.name.replace(" ", "%20"),
                "size": p.stat().st_size,
            })
    return items


def maybe_compress(raw: bytes, filename: str, compress: bool) -> tuple:
    """压缩过大的照片（长边 2000px，JPEG 85），显著减小仓库体积。"""
    if not compress or len(raw) < 500 * 1024:
        return raw, filename
    try:
        import io
        from PIL import Image, ImageOps
        im = Image.open(io.BytesIO(raw))
        im = ImageOps.exif_transpose(im)
        if max(im.size) > 2000:
            im.thumbnail((2000, 2000), Image.Resampling.LANCZOS)
        if im.mode in ("RGBA", "P", "LA"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im.convert("RGBA"), mask=im.convert("RGBA").split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85, optimize=True)
        out = buf.getvalue()
        if len(out) < len(raw):
            stem = Path(filename).stem
            return out, stem + ".jpg"
    except Exception:
        pass
    return raw, filename


def write_post(data: dict) -> dict:
    title = (data.get("title") or "").strip()
    if not title:
        raise ValueError("标题不能为空")
    content = normalize_body(data.get("content") or "")
    category = (data.get("category") or "随笔").strip() or "随笔"
    tags = data.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in re.split(r"[,，、]", tags) if t.strip()]
    date_str = (data.get("date") or "").strip()
    try:
        dt = datetime.strptime(date_str[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        try:
            dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        except Exception:
            dt = datetime.now().replace(microsecond=0)
    date_fmt = dt.strftime("%Y-%m-%d %H:%M:%S")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    old_path = (data.get("path") or "").strip()
    extra_lines = []
    if old_path:
        target = (ROOT / old_path).resolve()
        if not str(target).startswith(str(POSTS_DIR.resolve())) or target.suffix != ".md":
            raise ValueError("无效的文章路径")
        if not target.exists():
            raise ValueError("原文章不存在")
        # 编辑已发布文章时保留原日期、文件名与全部原有 front-matter 字段，
        # 确保老链接和来源标记（origin / permalink 等）不丢失。
        old = parse_post(target)
        date_fmt = old.get("date") or date_fmt
        permalink = old.get("permalink", "")
        old_text = target.read_text(encoding="utf-8")
        if old_text.startswith("---"):
            parts = old_text.split("---", 2)
            if len(parts) >= 3:
                for line in parts[1].splitlines():
                    if re.match(r"^(title|date|updated|categories|tags|comments):", line):
                        continue
                    if line.strip():
                        extra_lines.append(line)
    else:
        base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip()[:80]
        target = unique_path(POSTS_DIR, dt.strftime("%Y-%m-%d") + "-" + base + ".md")
        permalink = ""

    lines = [
        "---",
        "title: " + yaml_single(title),
        "date: " + date_fmt,
        "updated: " + now,
        "categories: " + yaml_single(category),
    ]
    if tags:
        lines.append("tags: [" + ", ".join(yaml_single(t) for t in tags) + "]")
    lines.extend(extra_lines)
    lines.append("comments: false")
    lines.append("---")
    lines.append("")
    lines.append(content.rstrip() + "\n")
    target.write_text("\n".join(lines), encoding="utf-8")
    rel = str(target.relative_to(ROOT)).replace("\\", "/")
    return {
        "path": rel,
        "filename": target.name,
        "url": post_url(rel, permalink),
        "overwrite": bool(old_path and rel in published_state["posts"]),
    }


def post_url(rel_path: str, permalink: str = "") -> str:
    if permalink:
        return quote(permalink, safe="/")
    stem = Path(rel_path).stem
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})-(.+)$", stem)
    if m:
        return "/" + "/".join((m.group(1), m.group(2), m.group(3), quote(m.group(4), safe=""))) + "/"
    return "/" + quote(stem, safe="") + "/"


def start_publish(message: str = "site updated from 写作台") -> bool:
    """在后台线程执行发布，让 /api/publish 立即返回、前端可实时轮询日志。"""
    with log_lock:
        if publish_state["running"]:
            return False
        publish_state["running"] = True
    threading.Thread(target=run_publish, args=(message,), daemon=True).start()
    return True


def run_publish(message: str = "site updated from 写作台"):
    try:
        publish_state["last_result"] = None
        with log_lock:
            publish_state["logs"] = []
        pending = pending_items()
        log(f"▶ 开始发布（待发布 {pending['total']} 项：文章 {len(pending['posts'])}、照片 {pending['photos']}）...")
        cmd = [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(PUBLISH_PS1), "-Message", message,
        ]
        proc = subprocess.Popen(
            cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        for line in proc.stdout:
            line = line.rstrip()
            if not line or "LF will be replaced by CRLF" in line or "CRLF will be replaced by LF" in line:
                continue
            log(line)
        code = proc.wait()
        ok = code == 0 and any("Pushed" in x or "Nothing to publish" in x for x in publish_state["logs"])
        if ok:
            save_published(current_snapshot())
            log("✔ 发布完成，线上版本快照已更新；之后编辑会自动标记为「待覆盖」")
            publish_state["last_result"] = "ok"
        else:
            publish_state["last_result"] = f"failed (exit {code})"
            log(f"✘ 发布失败（退出码 {code}），线上版本快照未变更")
    except Exception as e:
        publish_state["last_result"] = f"error: {e}"
        log("✘ 发布异常: " + str(e))
    finally:
        with log_lock:
            publish_state["running"] = False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 120 * 1024 * 1024:
            raise ValueError("请求过大")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        try:
            if path in ("/", "/index.html"):
                body = UI_FILE.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/state":
                snap = current_snapshot()
                posts = list_posts()
                for p in posts:
                    rel = p["path"]
                    p["published"] = rel in published_state["posts"]
                    p["dirty"] = published_state["posts"].get(rel) != snap["posts"].get(rel)
                    p["url"] = post_url(rel, p.get("permalink", ""))
                silhouette = list_silhouette()
                for s in silhouette:
                    s["dirty"] = published_state["silhouette"].get(s["name"]) != snap["silhouette"].get(s["name"])
                self._json({
                    "posts": posts,
                    "silhouette": silhouette,
                    "categories": CATEGORIES,
                    "publishing": publish_state["running"],
                    "last_result": publish_state["last_result"],
                    "published_at": published_state.get("published_at", ""),
                    "pending": pending_items(),
                    "logs": publish_state["logs"][-60:],
                })
            elif path == "/api/posts/read":
                rel = parse_qs(u.query).get("path", [""])[0]
                target = (ROOT / rel).resolve()
                if not str(target).startswith(str(POSTS_DIR.resolve())) or not target.exists():
                    self._json({"error": "文章不存在"}, 404)
                else:
                    self._json(parse_post(target))
            elif path == "/api/publish/log":
                self._json({
                    "running": publish_state["running"],
                    "last_result": publish_state["last_result"],
                    "published_at": published_state.get("published_at", ""),
                    "pending": pending_items(),
                    "logs": publish_state["logs"][-80:],
                })
            elif path.startswith("/images/"):
                rel = path[len("/images/"):]
                target = (IMAGES_DIR / rel).resolve()
                if not str(target).startswith(str(IMAGES_DIR.resolve())) or not target.is_file():
                    self._json({"error": "图片不存在"}, 404)
                else:
                    body = target.read_bytes()
                    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self.wfile.write(body)
            else:
                self._json({"error": "not found"}, 404)
        except Exception as e:
            self._json({"error": str(e)}, 500)

    def do_POST(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        try:
            data = self._body()
            if path == "/api/posts/save":
                self._json({"ok": True, **write_post(data)})
            elif path == "/api/images/post":
                raw = base64.b64decode(data.get("data", ""))
                if not raw or len(raw) > MAX_UPLOAD:
                    raise ValueError("图片为空或超过 40MB")
                filename = safe_name(data.get("filename", "photo.jpg"), "photo.jpg")
                if Path(filename).suffix.lower() not in IMAGE_EXTS:
                    filename += ".jpg"
                raw, filename = maybe_compress(raw, filename, True)
                month = datetime.now().strftime("%Y%m")
                dest = unique_path(POST_IMAGES_DIR / month, filename)
                dest.write_bytes(raw)
                url = "/images/posts/" + month + "/" + dest.name.replace(" ", "%20")
                caption = (data.get("caption") or dest.stem).strip()
                self._json({"ok": True, "url": url, "markdown": f"![{caption}]({url})"})
            elif path == "/api/images/silhouette":
                files = data.get("files") or []
                compress = bool(data.get("compress", True))
                saved = []
                for item in files:
                    raw = base64.b64decode(item.get("data", ""))
                    if not raw or len(raw) > MAX_UPLOAD:
                        raise ValueError("有图片为空或超过 40MB")
                    filename = safe_name(item.get("filename", "photo.jpg"), "photo.jpg")
                    if Path(filename).suffix.lower() not in IMAGE_EXTS:
                        filename += ".jpg"
                    raw, filename = maybe_compress(raw, filename, compress)
                    dest = unique_path(SILHOUETTE_DIR, filename)
                    dest.write_bytes(raw)
                    saved.append(dest.name)
                # 重建瀑布流数据与剪影文章
                proc = subprocess.run(
                    [sys.executable, str(BUILD_GALLERY)],
                    cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                if proc.returncode != 0:
                    raise RuntimeError("重建相册数据失败: " + proc.stderr)
                self._json({"ok": True, "saved": saved, "silhouette": list_silhouette()})
            elif path == "/api/publish":
                pending = pending_items()
                msg = (data.get("message") or "").strip()
                if not msg:
                    parts = []
                    if pending["posts"]:
                        parts.append(f"{len(pending['posts'])} post(s)")
                    if pending["photos"]:
                        parts.append(f"{pending['photos']} photo(s)")
                    msg = "site: update " + (" + ".join(parts) if parts else "site")
                started = start_publish(msg)
                self._json({"ok": True, "started": started, "pending": pending})
            else:
                self._json({"error": "not found"}, 404)
        except Exception as e:
            self._json({"error": str(e)}, 400)

    def do_DELETE(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        try:
            data = self._body()
            if path == "/api/posts/delete":
                rel = (data.get("path") or "").strip()
                target = (ROOT / rel).resolve()
                if not str(target).startswith(str(POSTS_DIR.resolve())) or target.name == "剪影.md":
                    raise ValueError("不允许删除此文件")
                TRASH_DIR.mkdir(parents=True, exist_ok=True)
                backup = unique_path(TRASH_DIR, target.name)
                target.replace(backup)
                self._json({"ok": True, "backup": str(backup.relative_to(ROOT)).replace("\\", "/")})
            elif path == "/api/images/silhouette":
                name = safe_name(data.get("name", ""))
                target = (SILHOUETTE_DIR / name).resolve()
                if not str(target).startswith(str(SILHOUETTE_DIR.resolve())) or not target.is_file():
                    raise ValueError("照片不存在")
                TRASH_DIR.mkdir(parents=True, exist_ok=True)
                target.replace(unique_path(TRASH_DIR, target.name))
                proc = subprocess.run(
                    [sys.executable, str(BUILD_GALLERY)],
                    cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                if proc.returncode != 0:
                    raise RuntimeError("重建相册数据失败")
                self._json({"ok": True, "silhouette": list_silhouette()})
            else:
                self._json({"error": "not found"}, 404)
        except Exception as e:
            self._json({"error": str(e)}, 400)


def pick_port(preferred=8765):
    for port in range(preferred, preferred + 20):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("没有可用的本地端口")


def main():
    load_published()
    port = pick_port()
    url = f"http://127.0.0.1:{port}/"
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("西倉写作台已启动:", url, flush=True)
    print("关闭这个窗口即可退出。", flush=True)
    if not os.environ.get("STUDIO_NO_BROWSER"):
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
