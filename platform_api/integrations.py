"""Restricted third-party adapters; secrets never enter browser responses."""

import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from urllib.parse import quote, urlsplit, urlunsplit
import zipfile
import httpx
from sqlalchemy import select
from fire_modeling.dataset import (
    publish, export_version, label_studio_tasks, import_label_studio, ready_manifest,
)
from fire_modeling.io import read_json, resolve_artifact, sha256
from .db import ROOT, STATE, Setting, Link, Run
from .services import root_for

publish_lock = threading.RLock()
review_lock = threading.RLock()
label_sync_lock = threading.Lock()
logger = logging.getLogger(__name__)


class LabelStudioError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def run_command(argv, cwd, timeout=180):
    env = {
        **os.environ,
        "DVC_NO_ANALYTICS": "1",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "GIT_TERMINAL_PROMPT": "0",
    }
    env.setdefault("DVC_SITE_CACHE_DIR", str(STATE / "dvc-site-cache"))
    p = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        shell=False,
    )
    if p.returncode:
        raise RuntimeError(" ".join(argv[1:4]) + ": " + (p.stdout + "\n" + p.stderr)[-6000:])
    return p.stdout.strip()


def dvc_publish(run, version_id, name, *, split_seed=42):
    """Publish only when add/commit/push and a manifest backup verification succeed."""
    with publish_lock:
        source = root_for(run)
        reviews = (
            read_json(source / "reviews.json").get("current", {})
            if (source / "reviews.json").exists()
            else {}
        )
        if not any(r.get("decision") == "approved" for r in reviews.values()):
            raise ValueError("No manually approved samples; review the images first")
        repo = STATE / "dvc-repository"
        repo.mkdir(exist_ok=True)
        remote = STATE / "dvc-backup"
        remote.mkdir(exist_ok=True)
        git = shutil.which("git")
        if not git:
            raise RuntimeError("缺少Git，请安装后重试")
        dvc = [sys.executable, "-m", "dvc"]
        if not (repo / ".git").exists():
            run_command([git, "init"], repo)
            run_command([git, "config", "user.name", "AI07 Local Workbench"], repo)
            run_command([git, "config", "user.email", "ai07@localhost"], repo)
            run_command([git, "config", "commit.gpgsign", "false"], repo)
        if not (repo / ".dvc").exists():
            run_command(dvc + ["init"], repo)
            # Relative local URLs avoid Windows drive/Unicode URL normalization and
            # remain valid when the same mounted repository is used by Linux.
            run_command(dvc + ["remote", "add", "-d", "local_backup", "../dvc-backup"], repo)
        target = repo / "datasets" / version_id
        if target.exists():
            raise ValueError("该版本目录已存在；请创建新版本")
        report = publish(
            root_for(run),
            target,
            name,
            seed=split_seed,
            training_only=run.route == "physics",
            require_all=run.route == "real",
        )
        export = ROOT / "artifacts/platform/exports" / version_id
        export_report = export_version(target, export)
        relative = "datasets/" + version_id
        run_command(dvc + ["add", relative], repo)
        run_command([git, "add", ".dvc", ".dvcignore", "datasets"], repo)
        run_command([git, "commit", "-m", f"Publish research snapshot {version_id}"], repo)
        commit = run_command([git, "rev-parse", "HEAD"], repo)
        run_command(dvc + ["push"], repo)
        # Independent metadata copy on the same local volume: not offsite protection.
        backup = remote / "manifests"
        backup.mkdir(exist_ok=True)
        shutil.copy2(target / "version.json", backup / f"{version_id}.json")
        if sha256(target / "version.json") != sha256(backup / f"{version_id}.json"):
            raise RuntimeError("备份核验失败")
        archive = ROOT / "artifacts/platform/archives" / f"{version_id}.zip"
        archive.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for file in export.rglob("*"):
                if file.is_file():
                    z.write(file, file.relative_to(export))
        return {
            "count": len(report["samples"]),
            "splits": report["counts"],
            "split_seed": split_seed,
            **({"split_policy": report["split_policy"]} if "split_policy" in report else {}),
            "commit": commit,
            "manifest_sha256": sha256(target / "version.json"),
            "formats": ["COCO", "YOLO"],
            "backup": "本地DVC remote已推送并核验清单；不是异机备份",
            "acceptance": "研究快照，不代表达到课程算法/规模验收",
            "export": export_report["count"],
        }


def label_config(db):
    row = db.get(Setting, "label_studio")
    return (
        row.value
        if row
        else {
            "url": os.getenv("AI07_LABEL_STUDIO_URL", "http://127.0.0.1:8080"),
            "token": os.getenv("AI07_LABEL_STUDIO_TOKEN", ""),
            "auth_type": "Token",
        }
    )


def label_request(config, method, path, **kwargs):
    if not config.get("token"):
        raise ValueError("请在工程设置中配置Label Studio服务令牌")
    # Fixed API paths only; no arbitrary URL supplied by labeling payloads.
    try:
        response = httpx.request(
            method,
            config["url"].rstrip("/") + "/api/" + path,
            headers={"Authorization": config.get("auth_type", "Token") + " " + config["token"]},
            timeout=30,
            follow_redirects=False,
            **kwargs,
        )
    except httpx.RequestError as exc:
        raise LabelStudioError(None, "无法连接 Label Studio，请稍后重试") from exc
    if not response.is_success:
        raise LabelStudioError(
            response.status_code, f"Label Studio {method} {path} 返回 HTTP {response.status_code}"
        )
    return response.json() if response.content else {}


def label_storage(config, images, project_id):
    # LS requires a project-owned storage record before serving local images.
    # Grant only this batch's image directory; never the shared artifacts root.
    relative = images.relative_to(ROOT / "artifacts").as_posix()
    path = "/data/artifacts/" + relative
    storages = label_request(config, "GET", f"storages/localfiles/?project={project_id}")
    if isinstance(storages, dict):
        storages = storages.get("results", [])
    if not any(s.get("path", "").rstrip("/") == path for s in storages):
        label_request(
            config,
            "POST",
            "storages/localfiles/",
            json={
                "project": project_id,
                "title": "AI07 batch images",
                "path": path,
                "use_blob_urls": True,
                "recursive_scan": False,
                "regex_filter": r"(?i).*\.(png|jpe?g|webp|bmp|gif|tiff?)$",
            },
        )


def lock_label_run(db, run_id):
    return db.scalar(select(Run).where(Run.id == run_id).with_for_update())


def _label_marker(run):
    return f"AI07 batch {run.project_id}/{run.id}"


def _find_label_project(config, run):
    page = 1
    while True:
        listing = label_request(
            config, "GET", "projects", params={"page": page, "page_size": 100}
        )
        for project in listing["results"]:
            if project.get("description") == _label_marker(run):
                return project
        if not listing.get("next"):
            return None
        page += 1


def _stage_label_image(source, target):
    if target.is_file():
        if source.samefile(target):
            return
        original, staged = source.stat(), target.stat()
        if (original.st_size, original.st_mtime_ns) == (staged.st_size, staged.st_mtime_ns):
            return
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        try:
            os.link(source, temporary)
        except OSError:
            shutil.copy2(source, temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _label_tasks(run):
    root = root_for(run)
    samples = ready_manifest(root)["samples"]
    tasks = label_studio_tasks(root, "http://unused.invalid")
    if not samples or len({sample["sample_id"] for sample in samples}) != len(samples):
        raise ValueError("批次没有可同步样本，或样本 ID 重复")
    sources = [resolve_artifact(root, sample["image"]) for sample in samples]
    if not all(source.is_file() for source in sources):
        raise ValueError("批次清单中的图片文件缺失")
    images = root / "images"
    if not all(source.is_relative_to(images) for source in sources):
        images = resolve_artifact(root, ".label-studio-images")
        for source in sources:
            target = resolve_artifact(images, source.relative_to(root).as_posix())
            _stage_label_image(source, target)
        sources = [images / source.relative_to(root) for source in sources]
    for task, sample, source in zip(tasks, samples, sources, strict=True):
        if task["data"]["sample_id"] != sample["sample_id"]:
            raise ValueError("批次清单在同步期间发生变化，请重试")
        relative = source.relative_to(ROOT / "artifacts").as_posix()
        task["data"]["image"] = "/data/local-files/?d=" + quote(relative)
    return images, tasks


def _linked_label_project(config, link):
    if not link:
        return None
    server = link.value.get("server")
    if server and server != config["url"].rstrip("/"):
        raise RuntimeError("该批次关联到其他 Label Studio 服务，请恢复原服务配置后重试")
    try:
        return label_request(config, "GET", f"projects/{link.value['project_id']}")
    except LabelStudioError as exc:
        if exc.status != 404:
            raise
        return None


def label_sync(db, run):
    # Callers hold label_sync_lock through commit for the local SQLite backend.
    run = lock_label_run(db, run.id)
    if not run:
        raise ValueError("批次已删除")
    config = label_config(db)
    if not config.get("token"):
        raise ValueError("请在工程设置中配置Label Studio服务令牌")
    images, tasks = _label_tasks(run)
    link = db.get(Link, run.id)
    linked_project = _linked_label_project(config, link)
    project = linked_project or _find_label_project(config, run)
    if not project:
        project = label_request(
            config,
            "POST",
            "projects/",
            json={
                "title": "AI07 · " + run.name,
                "description": _label_marker(run),
                "label_config": (ROOT / "configs/label_studio.xml").read_text(encoding="utf-8"),
            },
        )
    project_id = project["id"]
    label_storage(config, images, project_id)
    remote_tasks = label_request(
        config, "GET", f"projects/{project_id}/export?exportType=JSON&download_all_tasks=true"
    )
    by_sample = {task["data"].get("sample_id"): task for task in remote_tasks}
    missing = []
    for task in tasks:
        data = task["data"]
        remote = by_sample.get(data["sample_id"])
        if remote is None:
            missing.append(task)
        elif remote["data"].get("image") != data["image"]:
            label_request(
                config, "PATCH", f"tasks/{remote['id']}/", json={"data": {**remote["data"], **data}}
            )
    for offset in range(0, len(missing), 250):
        chunk = missing[offset : offset + 250]
        result = label_request(config, "POST", f"projects/{project_id}/import", json=chunk)
        if result.get("task_count") != len(chunk):
            raise RuntimeError("Label Studio 导入任务数不符，请重试同步")
    value = {
        **(link.value if linked_project else {}),
        "project_id": project_id,
        "server": config["url"].rstrip("/"),
        "task_count": len(tasks),
        "url": label_public_url(db) + f"/projects/{project_id}/data",
    }
    if link:
        link.value = value
    else:
        db.add(Link(run_id=run.id, value=value))
    return value


def delete_label_project(db, run):
    link = db.get(Link, run.id)
    config = label_config(db)
    if not link and not config.get("token"):
        return
    project = _linked_label_project(config, link) or _find_label_project(config, run)
    if project:
        try:
            label_request(config, "DELETE", f"projects/{project['id']}")
        except LabelStudioError as exc:
            if exc.status != 404:
                raise
    if link:
        db.delete(link)


def sync_pending_label_runs(session_factory, stop):
    while not stop.is_set():
        try:
            with session_factory() as db:
                config = label_config(db)
                pending = (
                    db.execute(
                        select(Run.id, Link.value)
                        .outerjoin(Link, Link.run_id == Run.id)
                        .where(Link.value["server"].as_string().is_(None))
                        .order_by(Run.created)
                    ).all()
                    if config.get("token")
                    else []
                )
            for run_id, _ in pending:
                if stop.is_set():
                    return
                try:
                    with label_sync_lock, session_factory.begin() as db:
                        run = lock_label_run(db, run_id)
                        link = db.get(Link, run_id) if run else None
                        if run and not (link and link.value.get("server")):
                            label_sync(db, run)
                except LabelStudioError as exc:
                    logger.warning("Label Studio sync deferred for %s: %s", run_id, exc)
                    if exc.status in {None, 401, 403, 429, 502, 503, 504}:
                        break
                except (OSError, RuntimeError, ValueError) as exc:
                    logger.warning("Label Studio sync deferred for %s: %s", run_id, exc)
        except Exception:
            logger.exception("Could not check for pending Label Studio batches")
        stop.wait(30)


def label_pull(db, run, reviewer):
    config = label_config(db)
    link = db.get(Link, run.id)
    if not link:
        raise ValueError("请先同步该批次到Label Studio")
    tasks = label_request(
        config, "GET", f"projects/{link.value['project_id']}/export?exportType=JSON"
    )
    completed = [
        t for t in tasks if any(not a.get("was_cancelled") for a in t.get("annotations", []))
    ]
    if not completed:
        raise ValueError("Label Studio中尚无已完成的人工标注")
    with review_lock:
        return import_label_studio(root_for(run), completed, reviewer)


def label_credentials():
    """Return service account credentials used to authenticate against Label Studio."""
    return {
        "username": os.getenv("AI07_LS_USERNAME", "ai07-service@localhost"),
        "password": os.getenv("AI07_LS_PASSWORD", ""),
    }


def label_public_url(db, request_host=None):
    """Resolve browser-facing Label Studio URL, aligning localhost/127.0.0.1 with the request host."""
    config = label_config(db)
    base = (
        os.getenv("AI07_LABEL_STUDIO_PUBLIC_URL") or config.get("url") or "http://localhost:8082"
    ).rstrip("/")
    if not request_host:
        return base
    req_host = urlsplit(f"//{request_host}").hostname
    parsed = urlsplit(base)
    if req_host in {"localhost", "127.0.0.1"} and parsed.hostname in {"localhost", "127.0.0.1"}:
        netloc = f"{req_host}:{parsed.port}" if parsed.port else req_host
        return urlunsplit(
            (parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment)
        ).rstrip("/")
    return base


def label_login_cookies(db):
    """Sign into Label Studio using the service account and return session cookies."""
    creds = label_credentials()
    if not creds["password"]:
        raise ValueError("未配置Label Studio服务账号密码")
    base = label_config(db)["url"].rstrip("/")
    with httpx.Client(base_url=base, timeout=15, follow_redirects=False) as client:
        page = client.get("/user/login/")
        csrf = page.cookies.get("csrftoken") or ""
        if not csrf and page.text:
            match = re.search(
                r'name=["\']csrfmiddlewaretoken["\']\s+value=["\']([^"\']+)["\']', page.text
            )
            if match:
                csrf = match.group(1)
        resp = client.post(
            "/user/login/",
            data={
                "email": creds["username"],
                "password": creds["password"],
                "csrfmiddlewaretoken": csrf,
            },
            headers={"Referer": base + "/user/login/"},
        )
        sessionid = client.cookies.get("sessionid") or resp.cookies.get("sessionid")
        if not sessionid:
            raise RuntimeError("Label Studio登录失败，请检查服务账号与密码")
        csrftoken = client.cookies.get("csrftoken") or resp.cookies.get("csrftoken") or csrf
        return {"sessionid": sessionid, "csrftoken": csrftoken}
