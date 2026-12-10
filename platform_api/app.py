"""Local research workbench API. Heavy algorithms run in an outbound host worker."""

from contextlib import asynccontextmanager
import asyncio
import hashlib
import hmac
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import threading
import time
from urllib.parse import urlsplit
import zipfile

from fastapi import FastAPI, Request, Response, HTTPException, Depends, UploadFile, File, Form
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import select, func, update
from sqlalchemy.exc import IntegrityError

from .db import (
    ROOT,
    STATE,
    engine,
    Session,
    User,
    Login,
    Project,
    Member,
    Scene,
    Job,
    Run,
    Version,
    Experiment,
    Event,
    Setting,
    Link,
    RealReference,
    ReferenceBinding,
    claimable_job,
)
from .services import (
    initialize,
    uid,
    audit,
    root_for,
    sample_views,
    run_view,
    job_view,
    hrr_curve,
    engineering,
    DEFAULT_PROJECT,
)
from .integrations import (
    dvc_publish,
    review_lock,
    delete_label_project,
    label_config,
    lock_label_run,
    label_sync,
    label_sync_lock,
    sync_pending_label_runs,
    label_pull,
    label_credentials,
    label_public_url,
    label_login_cookies,
)
from fire_modeling.config import SceneConfig
from fire_modeling.dataset import review, import_coco, import_unlabeled_images
from fire_modeling.io import read_json, write_json, resolve_artifact
from fire_modeling.quality import inspect_run
from fire_modeling.evaluation import physical_error, detection_metrics
from fire_modeling.physics import fds_input
from fire_modeling.simulation import load_simulation, FIELDS
from fire_modeling.io import sha256
from .firephantom import service_status as firephantom_status, PUBLIC_URL as FIREPHANTOM_PUBLIC_URL
from .payloads import require

REQUESTS = {"total": 0, "errors": 0}
started = time.time()
setup_lock = threading.Lock()
ADMIN_ROLES = {"admin"}
BUILDERS = {"admin", "researcher"}
REVIEWERS = {"admin", "researcher", "reviewer"}
WRITERS = {"admin", "researcher", "reviewer"}
LEGACY_ROLE_MAP = {
    "architect": "admin",
    "developer": "researcher",
    "product": "researcher",
    "ops": "researcher",
    "tester": "reviewer",
}


def normalize_role(role: str | None, default: str = "researcher") -> str:
    raw = str(role or default).strip()
    return LEGACY_ROLE_MAP.get(raw, raw)


def require_login_enabled() -> bool:
    return os.getenv("AI07_REQUIRE_LOGIN", "1") != "0"


@asynccontextmanager
async def lifespan(app):
    initialize()
    stop_label_sync = threading.Event()
    label_sync_thread = threading.Thread(
        target=sync_pending_label_runs,
        args=(Session, stop_label_sync),
        name="label-studio-sync",
        daemon=True,
    )
    label_sync_thread.start()
    try:
        yield
    finally:
        stop_label_sync.set()
        await asyncio.to_thread(label_sync_thread.join, 2)


app = FastAPI(title="AI-07 火焰数据工作台", version="0.2.0", lifespan=lifespan)


def _metrics_allowed(request):
    token = os.getenv("AI07_METRICS_TOKEN", "")
    return not token or hmac.compare_digest(request.headers.get("x-metrics-token", ""), token)


@app.middleware("http")
async def protect_origin(request, call_next):
    REQUESTS["total"] += 1
    path = request.url.path
    public_auth = {
        "/api/auth",
        "/api/login",
        "/api/logout",
        "/api/setup",
        "/api/register",
        "/api/health",
    }
    protected = path.startswith("/api/") or path in {"/docs", "/openapi.json", "/metrics"}
    # Internal worker endpoints enforce their own shared-key authentication.
    if (
        require_login_enabled()
        and protected
        and path not in public_auth
        and not path.startswith("/api/internal/")
        and not (path == "/metrics" and _metrics_allowed(request))
    ):
        with Session() as db:
            if current_user(request, db) is None:
                return JSONResponse(
                    {"detail": "请先登录工作台"},
                    status_code=401,
                    headers={"Cache-Control": "no-store"},
                )
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        allowed = {
            f"http://{h}:{p}" for h in ("localhost", "127.0.0.1") for p in (3000, 5173, 8090, 8088)
        }
        allowed.update(filter(None, os.getenv("AI07_ALLOWED_ORIGINS", "").split(",")))
        # Any ingress that serves this same host (temporary tunnel, Tailscale
        # Funnel, reverse proxy) is same-origin; only true cross-site posts are
        # rejected, so a new public entry does not need an allowlist update.
        same_host = (
            bool(origin)
            and urlsplit(origin).netloc.lower() == (request.headers.get("host") or "").lower()
        )
        if origin and origin not in allowed and not same_host:
            return JSONResponse({"detail": "请求来源不受信任"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-store"
    if response.status_code >= 400:
        REQUESTS["errors"] += 1
    return response


@app.exception_handler(ValueError)
async def value_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(RuntimeError)
async def runtime_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=409)


def db_session():
    with Session() as db:
        yield db


def current_user(request: Request, db=Depends(db_session)):
    token = request.cookies.get("ai07_session", "")
    record = db.get(Login, hashlib.sha256(token.encode()).hexdigest()) if token else None
    return db.get(User, record.user_id) if record and record.expires > time.time() else None


def user_view(user):
    return (
        {"id": user.id, "username": user.username, "role": normalize_role(user.role)}
        if user
        else None
    )


def access(db, user, project, write=False, roles=None):
    if not db.get(Project, project):
        raise HTTPException(404, "项目不存在")
    if user is None:
        if not require_login_enabled() and project == DEFAULT_PROJECT and not write:
            return
        raise HTTPException(401, "请先登录工作台")
    if not db.get(Member, (project, user.id)):
        raise HTTPException(403, "没有该项目的访问权限")
    role = normalize_role(user.role)
    if write and role not in ((roles or WRITERS) | ADMIN_ROLES):
        raise HTTPException(403, "当前角色没有该操作权限")


def scoped(db, model, id, user, write=False, roles=None):
    row = db.get(model, id)
    if not row:
        raise HTTPException(404, "记录不存在")
    access(db, user, row.project_id, write, roles)
    return row


@app.get("/api/auth")
def auth(user=Depends(current_user), db=Depends(db_session)):
    first = db.scalar(select(func.count()).select_from(User)) == 0
    return {
        "user": user_view(user),
        "setup_required": first,
        "require_login": require_login_enabled(),
        "registration_open": first or os.getenv("AI07_MANAGED_ACCOUNTS") != "1",
    }


def password_hash(password, salt=None):
    if not isinstance(password, str) or len(password) < 10 or len(password) > 256:
        raise ValueError("密码需为10至256位")
    salt = salt or secrets.token_hex(16)
    return (
        salt + ":" + hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 240000).hex()
    )


def login_cookie(response, user, db):
    token = secrets.token_urlsafe(40)
    db.add(
        Login(
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            user_id=user.id,
            expires=time.time() + 43200,
        )
    )
    response.set_cookie(
        "ai07_session",
        token,
        httponly=True,
        samesite="strict",
        max_age=43200,
        secure=os.getenv("AI07_SECURE_COOKIE") == "1",
    )


@app.post("/api/setup")
def setup(data: dict, response: Response, db=Depends(db_session)):
    with setup_lock:
        if db.scalar(select(func.count()).select_from(User)):
            raise HTTPException(409, "管理员已创建，请登录")
        username = str(data.get("username", "")).strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{3,32}", username):
            raise ValueError("用户名需为3至32位字母、数字或下划线")
        user = User(
            id=uid(),
            username=username,
            password_hash=password_hash(data.get("password")),
            role="admin",
        )
        db.add(user)
        db.add(Member(project_id=DEFAULT_PROJECT, user_id=user.id))
        db.get(Project, DEFAULT_PROJECT).owner_id = user.id
        login_cookie(response, user, db)
        audit(db, DEFAULT_PROJECT, user.username, "创建管理员账户")
        db.commit()
        return user_view(user)


@app.post("/api/login")
def login(data: dict, response: Response, db=Depends(db_session)):
    user = db.scalar(select(User).where(User.username == data.get("username")))
    try:
        valid = user and hmac.compare_digest(
            password_hash(data.get("password"), user.password_hash.split(":")[0]),
            user.password_hash,
        )
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(401, "用户名或密码不正确")
    login_cookie(response, user, db)
    db.commit()
    return user_view(user)


@app.post("/api/register")
def register(data: dict, response: Response, db=Depends(db_session)):
    if os.getenv("AI07_MANAGED_ACCOUNTS") == "1":
        if db.scalar(select(func.count()).select_from(User)):
            raise HTTPException(403, "请联系管理员创建账户")
        return setup(data, response, db)
    username = str(data.get("username", "")).strip()
    role = normalize_role(data.get("role"), "researcher")
    if role == "admin":
        role = "researcher"
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,32}", username):
        raise ValueError("用户名需为3至32位字母、数字或下划线")
    if role not in WRITERS:
        raise ValueError("所选角色不存在")
    if db.scalar(select(User).where(User.username == username)):
        raise HTTPException(409, "用户名已被注册")
    user = User(
        id=uid(), username=username, password_hash=password_hash(data.get("password")), role=role
    )
    db.add(user)
    db.add(Member(project_id=DEFAULT_PROJECT, user_id=user.id))
    login_cookie(response, user, db)
    audit(db, DEFAULT_PROJECT, username, "自助注册", role=role)
    db.commit()
    return user_view(user)


@app.post("/api/logout")
def logout(request: Request, response: Response, db=Depends(db_session)):
    token = request.cookies.get("ai07_session", "")
    record = db.get(Login, hashlib.sha256(token.encode()).hexdigest())
    if record:
        db.delete(record)
        db.commit()
    response.delete_cookie("ai07_session")
    return {"ok": True}


@app.get("/api/projects")
def projects(user=Depends(current_user), db=Depends(db_session)):
    ids = (
        list(db.scalars(select(Member.project_id).where(Member.user_id == user.id)))
        if user
        else [DEFAULT_PROJECT]
    )
    return [
        {"id": p.id, "name": p.name} for p in db.scalars(select(Project).where(Project.id.in_(ids)))
    ]


@app.post("/api/projects")
def create_project(data: dict, user=Depends(current_user), db=Depends(db_session)):
    if not user or normalize_role(user.role) not in ADMIN_ROLES:
        raise HTTPException(403, "仅管理员可创建项目")
    name = str(data.get("name", "")).strip()
    if not 1 <= len(name) <= 80:
        raise ValueError("请输入1至80字的项目名称")
    id = uid()
    db.add(Project(id=id, name=name, owner_id=user.id))
    db.add(Member(project_id=id, user_id=user.id))
    db.commit()
    return {"id": id, "name": name}


@app.get("/api/projects/{project}/users")
def users(project: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project, True, ADMIN_ROLES)
    ids = list(db.scalars(select(Member.user_id).where(Member.project_id == project)))
    return [user_view(u) for u in db.scalars(select(User).where(User.id.in_(ids)))]


@app.post("/api/projects/{project}/users")
def create_user(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project, True, ADMIN_ROLES)
    name = str(data.get("username", ""))
    role = normalize_role(data.get("role"), "researcher")
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,32}", name) or role not in WRITERS:
        raise ValueError("用户名或角色不合法")
    if db.scalar(select(User).where(User.username == name)):
        raise ValueError("用户名已存在")
    row = User(
        id=uid(), username=name, password_hash=password_hash(data.get("password")), role=role
    )
    db.add(row)
    db.add(Member(project_id=project, user_id=row.id))
    audit(db, project, user.username, "添加项目成员", username=name, role=role)
    db.commit()
    return user_view(row)


@app.get("/api/projects/{project}/scenes")
def scenes(project: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project)
    scene_id = Event.detail["scene"].as_string()
    activity = (
        select(scene_id.label("scene_id"), func.max(Event.created).label("updated_at"))
        .where(
            Event.project_id == project,
            Event.action.in_(
                (
                    "保存场景",
                    "更新三维场景",
                    "创建模板场景",
                    "新增可编辑场景模板",
                    "创建原版功能验证场景",
                    "创建独立验证场景",
                    "创建视频验证场景",
                    "登记独立三维编辑验证场景与任务",
                )
            ),
        )
        .group_by(scene_id)
        .subquery()
    )
    rows = db.execute(
        select(Scene, activity.c.updated_at)
        .outerjoin(activity, activity.c.scene_id == Scene.id)
        .where(Scene.project_id == project)
    )
    return [
        {"id": scene.id, "name": scene.name, "config": scene.config, "updated_at": updated_at}
        for scene, updated_at in rows
    ]


@app.post("/api/projects/{project}/scenes")
def save_scene(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project, True, BUILDERS)
    require(data, "config")
    from .scene_editor import assert_assets

    assert_assets(ROOT, project, data["config"].get("editor_scene"))
    config = SceneConfig.from_dict(data["config"])
    row = Scene(
        id=uid(),
        name=str(data.get("name", config.scene_id))[:80],
        project_id=project,
        config=config.to_dict(),
    )
    db.add(row)
    audit(db, project, user.username, "保存场景", scene=row.id)
    db.commit()
    return {"id": row.id}


@app.get("/api/projects/{project}/scene-editor/catalog")
def editor_catalog(project: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project)
    from .scene_editor import catalog, uploads

    return {**catalog(ROOT, project, include_repo_library=True), "uploads": uploads(ROOT, project)}


@app.post("/api/projects/{project}/scene-editor/preview")
def editor_preview(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project)
    from .scene_editor import assert_assets
    from fire_modeling.editor_contract import normalize_scene, upstream

    assert_assets(ROOT, project, data)
    s = normalize_scene(data)
    return upstream().layout_preview(
        s["scenario"],
        s["placements"],
        s["origin_fuel"],
        origin=s["origin"],
        cameras=s["cameras"],
        gas_domain_override=s["gas_domain"],
        viewpoints=s["viewpoints"],
        lights=s["lights"],
        simulation=s["simulation"],
        structures=s["structures"],
        domain=s["domain"],
        frame_count=1,
    )


@app.put("/api/projects/{project}/scenes/{id}")
def update_editor_scene(
    project: str, id: str, data: dict, user=Depends(current_user), db=Depends(db_session)
):
    access(db, user, project, True, BUILDERS)
    row = db.scalar(select(Scene).where(Scene.id == id).with_for_update())
    if not row or row.project_id != project:
        raise HTTPException(404, "场景不存在")
    from .scene_editor import assert_assets
    from fire_modeling.editor_contract import bind_config

    if not isinstance(data.get("editor_scene"), dict):
        raise ValueError("请提供完整的三维场景对象")
    assert_assets(ROOT, project, data.get("editor_scene"))
    current = (row.config.get("editor_scene") or {}).get("revision", 0)
    if data.get("expected_revision") != current:
        raise HTTPException(409, "场景已由其他人修改，请重新载入后再保存")
    raw = {**data["editor_scene"], "revision": current + 1}
    config = bind_config(row.config, raw)
    row.config = config.to_dict()
    row.name = str(data.get("name", row.name))[:80]
    audit(db, project, user.username, "更新三维场景", scene=id, revision=current + 1)
    db.commit()
    return {"id": id, "name": row.name, "config": row.config}


@app.delete("/api/projects/{project}/scenes/{id}")
def delete_scene(project: str, id: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project, True, BUILDERS)
    row = db.scalar(select(Scene).where(Scene.id == id).with_for_update())
    if not row or row.project_id != project:
        raise HTTPException(404, "场景不存在")
    active_jobs = db.scalars(
        select(Job).where(Job.project_id == project, Job.status.in_(("queued", "running")))
    ).all()
    for job in active_jobs:
        payload = job.payload or {}
        if payload.get("scene_id") == id or id in (payload.get("scene_ids") or []):
            raise HTTPException(409, "该场景尚有排队或运行中的任务，请先在任务中心取消后再删除")
    binding = db.get(ReferenceBinding, id)
    if binding and binding.project_id == project:
        db.delete(binding)
    name = row.name
    db.delete(row)
    audit(db, project, user.username, "删除场景", scene=id, name=name)
    db.commit()
    return {"deleted": True, "id": id}


@app.post("/api/projects/{project}/scene-assets")
async def upload_scene_asset(
    project: str, file: UploadFile = File(...), user=Depends(current_user), db=Depends(db_session)
):
    access(db, user, project, True, BUILDERS)
    if not str(file.filename).lower().endswith(".glb"):
        raise ValueError("请上传GLB模型")
    from .scene_editor import store_asset

    with review_lock:
        record = store_asset(ROOT, project, await file.read(8 * 1024 * 1024 + 1), file.filename)
    audit(db, project, user.username, "上传场景模型", asset=record["asset_id"])
    db.commit()
    return record


@app.get("/api/projects/{project}/scene-assets/{kind}/{filename}")
def get_scene_asset(
    project: str, kind: str, filename: str, user=Depends(current_user), db=Depends(db_session)
):
    access(db, user, project)
    from .scene_editor import asset_file

    file = asset_file(ROOT, project, kind, filename, include_repo_library=True)
    if not file.is_file():
        raise HTTPException(404, "模型文件不存在")
    return FileResponse(file, media_type="model/gltf-binary")


@app.get("/api/projects/{project}/overview")
def overview(
    project: str, user=Depends(current_user), db=Depends(db_session), include_jobs: bool = True
):
    access(db, user, project)
    runs = list(
        db.scalars(select(Run).where(Run.project_id == project).order_by(Run.created.desc()))
    )
    run_samples = [(run, sample_views(run)) for run in runs]
    all_samples = [sample for _, rows in run_samples for sample in rows]
    recent_jobs = (
        select(Job).where(Job.project_id == project).order_by(Job.created.desc()).limit(12)
    )
    jobs = list(db.scalars(recent_jobs)) if include_jobs else []
    statuses = (
        [job.status for job in jobs]
        if include_jobs
        else db.scalars(recent_jobs.with_only_columns(Job.status)).all()
    )
    return {
        "runs": [run_view(run, rows) for run, rows in run_samples],
        "samples": len(all_samples),
        "approved": sum(s["review_status"] == "approved" for s in all_samples),
        "pending": sum(s["review_status"] == "pending" for s in all_samples),
        "enhanced": sum(s["source"] == "diffusion" for s in all_samples),
        "real": sum(s["source"] == "real" for s in all_samples),
        "running": sum(status in {"queued", "running"} for status in statuses),
        "jobs": [job_view(j) for j in jobs],
        "featured": sorted(all_samples, key=lambda s: s["route"] != "physics")[:6],
        "curve": next((c for r in runs if (c := hrr_curve(r))), []),
    }


@app.get("/api/projects/{project}/samples")
def samples(project: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project)
    return [
        s for r in db.scalars(select(Run).where(Run.project_id == project)) for s in sample_views(r)
    ]


@app.get("/api/runs/{id}/samples/{sample_id}/{kind}")
def image(id: str, sample_id: str, kind: str, user=Depends(current_user), db=Depends(db_session)):
    run = scoped(db, Run, id, user)
    root = root_for(run)
    manifest = read_json(root / "manifest.json")
    sample = next((s for s in manifest.get("samples", []) if s["sample_id"] == sample_id), None)
    if not sample or kind not in {"image", "mask"} or not sample.get(kind):
        raise HTTPException(404, "图像不存在")
    return FileResponse(resolve_artifact(root, sample[kind]), media_type="image/png")


@app.post("/api/runs/{id}/review")
def review_sample(id: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    run = scoped(db, Run, id, user, True, REVIEWERS)
    require(data, "sample_id", "decision")
    with review_lock:
        review(
            root_for(run),
            data["sample_id"],
            user.username,
            data["decision"],
            data.get("boxes"),
            data.get("timing"),
            data.get("real_scene"),
        )
    audit(
        db,
        run.project_id,
        user.username,
        "审核样本",
        sample=data["sample_id"],
        decision=data["decision"],
    )
    db.commit()
    from .label_bridge import status as label_status

    return {"ok": True, "label_studio": label_status(db, run)}


@app.post("/api/runs/{id}/real-scene")
def batch_real_scene(id: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    run = scoped(db, Run, id, user, True, REVIEWERS)
    if run.route != "real":
        raise ValueError("仅真实数据批次支持批量设置真实场景")
    sample_ids = data.get("sample_ids")
    scene_type = data.get("real_scene")
    if (
        not isinstance(sample_ids, list)
        or not sample_ids
        or any(not isinstance(sid, str) for sid in sample_ids)
        or not isinstance(scene_type, str)
    ):
        raise ValueError("请提供有效的样本列表与真实场景类型")
    from fire_modeling.dataset import set_real_scene_batch

    with review_lock:
        updated = set_real_scene_batch(root_for(run), sample_ids, scene_type)
    audit(
        db,
        run.project_id,
        user.username,
        "批量归类真实场景",
        run=run.id,
        real_scene=scene_type,
        count=updated,
    )
    db.commit()
    return {"ok": True, "updated": updated, "real_scene": scene_type}


@app.get("/api/projects/{project}/timing")
def timing_stats(project: str, user=Depends(current_user), db=Depends(db_session)):
    scoped_projects = db.scalars(select(Run).where(Run.project_id == project))
    modes: dict[str, dict] = {}
    for run in scoped_projects:
        path = root_for(run) / "reviews.json"
        if not path.exists():
            continue
        for revision in read_json(path).get("history", []):
            timing = revision.get("timing")
            if not timing:
                continue
            mode = timing["mode"]
            slot = modes.setdefault(mode, {"count": 0, "total_active_s": 0.0, "runs": set()})
            slot["count"] += 1
            slot["total_active_s"] += timing["active_s"]
            slot["runs"].add(run.id)
    payload = {
        mode: {
            "count": v["count"],
            "total_active_s": round(v["total_active_s"], 1),
            "mean_active_s_per_sample": round(v["total_active_s"] / v["count"], 1)
            if v["count"]
            else 0,
            "runs": sorted(v["runs"]),
        }
        for mode, v in modes.items()
    }
    if not any(v["count"] for v in modes.values()):
        payload["note"] = "尚无人工标注计时记录；在样本页框选审核会自动累计有效操作时长。"
    return payload


@app.post("/api/runs/{id}/quality")
def inspect(id: str, user=Depends(current_user), db=Depends(db_session)):
    run = scoped(db, Run, id, user, True)
    root = root_for(run)
    report = inspect_run(root, read_json(root / "manifest.json"))
    write_json(root / "quality.json", report)
    audit(db, run.project_id, user.username, "运行结构质检", count=report["count"])
    db.commit()
    return report


@app.delete("/api/runs/{id}")
def delete_run(id: str, user=Depends(current_user), db=Depends(db_session)):
    with label_sync_lock, review_lock:
        scoped(db, Run, id, user, True, BUILDERS)
        run = lock_label_run(db, id)
        if run is None:
            raise HTTPException(404, "记录不存在")
        return _delete_run(db, run, user)


def _delete_run(db, run, user):
    id = run.id
    project = run.project_id
    active_jobs = db.scalars(
        select(Job).where(Job.project_id == project, Job.status.in_(("queued", "running")))
    ).all()
    for job in active_jobs:
        payload = job.payload or {}
        if payload.get("run_id") == id or payload.get("source_simulation_id") == id:
            raise HTTPException(409, "该批次尚有排队或运行中的任务，请先取消后再删除")
    for version in db.scalars(select(Version).where(Version.project_id == project)):
        if version.status == "staging":
            raise HTTPException(409, "当前有正在发布的数据版本，请稍后再试")
        source_ids = (version.result or {}).get("source_run_ids") or []
        if version.run_id == id or id in source_ids:
            raise HTTPException(
                409, f"该批次已被数据版本「{version.name}」引用，请先删除对应版本后再删批次"
            )
    for ref in db.scalars(select(RealReference).where(RealReference.project_id == project)):
        if ref.run_id == id:
            raise HTTPException(
                409, f"该批次已被已冻结真实参照「{ref.name}」引用，请先解除参照后再删"
            )
    run_name = run.name
    target = root_for(run).resolve()
    artifacts_root = (ROOT / "artifacts").resolve()
    delete_label_project(db, run)
    db.delete(run)
    audit(db, project, user.username, "删除数据批次", run=id, name=run_name)
    db.commit()
    if target.exists() and target.is_dir() and target.is_relative_to(artifacts_root):
        shutil.rmtree(target, ignore_errors=True)
    return {"deleted": True, "id": id}


@app.get("/api/runs/{id}/label-studio")
def label_studio_status(id: str, user=Depends(current_user), db=Depends(db_session)):
    from .label_bridge import status

    return status(db, scoped(db, Run, id, user))


@app.post("/api/runs/{id}/label-studio/{action}")
def label_studio(id: str, action: str, user=Depends(current_user), db=Depends(db_session)):
    run = scoped(db, Run, id, user, True, REVIEWERS)
    if action == "sync":
        with label_sync_lock:
            result = label_sync(db, run)
            audit(db, run.project_id, user.username, "Label Studio " + action)
            db.commit()
        return result
    elif action == "push":
        from .label_bridge import push

        result = push(db, run)
    elif action == "pull":
        from .label_bridge import acknowledge_pull

        result = {"imported": label_pull(db, run, user.username)}
        acknowledge_pull(db, run)
    else:
        raise HTTPException(404, "未知操作")
    audit(db, run.project_id, user.username, "Label Studio " + action)
    db.commit()
    return result


@app.get("/api/projects/{project}/jobs")
def jobs(project: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project)
    return [
        job_view(j)
        for j in db.scalars(
            select(Job).where(Job.project_id == project).order_by(Job.created.desc()).limit(100)
        )
    ]


@app.get("/api/projects/{project}/jobs/revision")
def jobs_revision(project: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project)
    rows = db.execute(
        select(Job.id, Job.updated, Job.status)
        .where(Job.project_id == project)
        .order_by(Job.created.desc())
        .limit(100)
    ).all()
    completed = [(id, status) for id, _, status in rows if status not in {"queued", "running"}]
    return {
        "revision": hashlib.sha256(repr(rows).encode()).hexdigest(),
        "completed_revision": hashlib.sha256(repr(completed).encode()).hexdigest(),
    }


def enqueue(db, project, user, payload, kind="generate"):
    if kind == "detector-inference" and os.getenv("AI07_GPU_ENABLED") == "0":
        raise ValueError(
            "当前部署未启用检测运行环境；请使用 start.ps1 -Gpu / start.sh --gpu 后重试"
        )
    if os.getenv("AI07_GPU_ENABLED") == "0" and (
        kind in {"fid", "detector-pair"}
        or (payload.get("enhance") and payload.get("route") == "physics")
    ):
        raise ValueError(
            "当前部署未启用GPU环境；请关闭扩散增强，或使用 start.ps1 -Gpu / start.sh --gpu 准备GPU依赖后重试"
        )
    key = str(payload.get("idempotency_key", ""))
    if not 8 <= len(key) <= 100:
        raise ValueError("请求需包含8至100位幂等键")
    old = db.scalar(select(Job).where(Job.project_id == project, Job.idempotency_key == key))
    if old:
        return job_view(old)
    row = Job(id=uid(), project_id=project, idempotency_key=key, payload=payload, kind=kind)
    db.add(row)
    audit(db, project, user.username, "提交任务", job=row.id, kind=kind)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        row = db.scalar(select(Job).where(Job.project_id == project, Job.idempotency_key == key))
    return job_view(row)


@app.post("/api/projects/{project}/jobs")
def create_job(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project, True, BUILDERS)
    data = {**data, "real_reference": None}
    if data.get("source_simulation_id"):
        source = scoped(db, Job, str(data["source_simulation_id"]), user)
        if source.project_id != project or source.kind != "video" or source.status != "succeeded":
            raise ValueError("请选择同项目已完成的视频仿真任务")
        data = {
            **data,
            "config": source.payload["config"],
            "scene_id": source.payload["scene_id"],
            "route": "physics",
            "real_reference": source.payload.get("real_reference"),
        }
    require(data, "config")
    from .scene_editor import assert_assets

    assert_assets(ROOT, project, data["config"].get("editor_scene"))
    from fire_modeling.editor_contract import bind_config

    config = (
        bind_config(data["config"], data["config"]["editor_scene"])
        if data["config"].get("editor_scene")
        else SceneConfig.from_dict(data["config"])
    )
    data = {**data, "config": config.to_dict()}
    route = data.get("route", "physics")
    count = data.get("count", 2)
    if route not in {"physics", "preview"} or type(count) is not int or not 1 <= count <= 100:
        raise ValueError("路线或数量不合法（每批1至100张）")
    if route == "physics" and (config.width > 768 or config.height > 768 or config.duration_s > 60):
        raise ValueError("本机交互批次暂限制≤768px、FDS≤60秒；大批次请离线验证资源后运行")
    if route == "physics":
        simulation_config(data)
    return enqueue(
        db,
        project,
        user,
        {
            **data,
            "config": config.to_dict(),
            "route": route,
            "enhance": bool(data.get("enhance", True)),
            "pipeline_schema": "fds-volume-v1" if route == "physics" else "preview-v1",
        },
    )


@app.post("/api/jobs/{id}/{action}")
def job_action(id: str, action: str, user=Depends(current_user), db=Depends(db_session)):
    job = scoped(db, Job, id, user, True, BUILDERS)
    if action == "cancel":
        if job.status not in {"queued", "running"}:
            raise ValueError("该任务已经结束")
        job.cancel_requested = True
        if job.status == "queued":
            job.status = "cancelled"
            job.stage = "cancelled"
        audit(db, job.project_id, user.username, "请求取消", job=id)
        db.commit()
        return job_view(job)
    if action == "retry":
        if job.status not in {"failed", "interrupted", "cancelled"}:
            raise ValueError("只能重试失败或中断任务")
        return enqueue(
            db,
            job.project_id,
            user,
            {
                **job.payload,
                "idempotency_key": uid(),
                "retry_of": job.id,
                **({"resume_from": job.id} if job.kind in {"video", "synthesis"} else {}),
            },
            job.kind,
        )
    raise HTTPException(404, "未知任务操作")


@app.get("/api/simulation-engines")
def simulation_engines():
    return {
        "engine": "fds",
        "solver_repository": "https://github.com/firemodels/fds",
        "reader_repository": "https://github.com/FireDynamics/fdsreader",
        "reader_version": "1.14.0",
        "transport": "HTTP JSON → persistent job → Compose CLI → FDS files → fdsreader → JSON",
        "max_cells": 120000,
        "max_duration_s": 60,
        "schema": "ai07.simulation.v1",
    }


@app.get("/api/integrations/firephantom")
def firephantom_integration():
    return firephantom_status()


@app.get("/api/integrations/firephantom/open")
def open_firephantom():
    if not firephantom_status()["available"]:
        raise HTTPException(
            503, "FirePhantom未启动，请在项目根目录运行 scripts/start-firephantom.ps1"
        )
    return RedirectResponse(FIREPHANTOM_PUBLIC_URL, status_code=307)


def simulation_config(data):
    if not isinstance(data.get("config"), dict):
        raise ValueError("请提供完整的config场景配置对象")
    from fire_modeling.editor_contract import bind_config

    config = (
        bind_config(data["config"], data["config"]["editor_scene"])
        if data["config"].get("editor_scene")
        else SceneConfig.from_dict(data["config"])
    )
    cells = math.prod(round(n / config.cell_size_m) for n in config.room_size_m)
    if cells > 120000:
        raise ValueError(
            f"未创建作业：当前FDS网格为{cells:,}个，超过本机120,000个上限。请在渲染设置选择推荐网格或缩小计算域；缩短时长不能减少网格数量"
        )
    if config.duration_s > 60:
        raise ValueError("未创建作业：FDS求解时长不能超过60秒")
    return config


@app.post("/api/projects/{project}/simulations/preview-input")
def preview_simulation_input(
    project: str, data: dict, user=Depends(current_user), db=Depends(db_session)
):
    access(db, user, project)
    from .scene_editor import assert_assets

    assert_assets(ROOT, project, data.get("config", {}).get("editor_scene"))
    config = simulation_config(data)
    return {"engine": "fds", "filename": config.scene_id + ".fds", "content": fds_input(config)}


@app.post("/api/projects/{project}/simulation-videos")
def create_simulation_video(
    project: str, data: dict, user=Depends(current_user), db=Depends(db_session)
):
    access(db, user, project, True, BUILDERS)
    scene = scoped(db, Scene, str(data.get("scene_id", "")), user)
    if scene.project_id != project or not scene.config.get("editor_scene"):
        raise ValueError("请先保存三维编辑场景")
    revision = scene.config["editor_scene"]["revision"]
    if data.get("scene_revision") != revision:
        raise HTTPException(409, "场景已改变，请重新载入后提交")
    overrides = data.get("parameters") or {}
    if not isinstance(overrides, dict) or set(overrides) - {
        "cell_size_m",
        "duration_s",
        "peak_hrr_kw",
        "width",
        "height",
        "render_samples",
    }:
        raise ValueError("未知仿真参数")
    config = simulation_config({"config": {**scene.config, **overrides}})
    if config.duration_s > 12 or max(config.width, config.height) > 768:
        raise ValueError("交互视频限12秒、768px；可选择较短时长或较小图像")
    from .scene_editor import assert_assets

    assert_assets(ROOT, project, config.editor_scene)
    from .references import capture_binding

    real_reference = capture_binding(db, scene)
    return enqueue(
        db,
        project,
        user,
        {
            "scene_id": scene.id,
            "scene_revision": revision,
            "config": config.to_dict(),
            "name": scene.name + " · 仿真视频",
            "route": "physics",
            "enhance": False,
            "real_reference": real_reference,
            "idempotency_key": data.get("idempotency_key", ""),
        },
        kind="video",
    )


def _resolve_video_frame_path(job_dir: Path, entry: dict, kind: str = "image") -> Path:
    job_root = job_dir.resolve()
    video_dir = (job_root / "video").resolve()
    raw = Path(entry["file"])
    image_path = raw.resolve() if raw.is_absolute() else (video_dir / raw).resolve()
    if not image_path.is_relative_to(job_root):
        raise HTTPException(400, "帧路径越界")
    if kind == "image":
        if not image_path.is_file():
            raise HTTPException(404, "帧图像不存在")
        return image_path
    if kind == "mask":
        candidates = [
            image_path.parent / "mask.png",
            image_path.parent.parent / "masks" / image_path.name,
            *sorted((image_path.parent.parent / "mask").glob(f"{image_path.stem}_flame_*.png")),
        ]
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved.is_relative_to(job_root) and resolved.is_file():
                return resolved
        raise HTTPException(404, "帧掩码不存在")
    raise HTTPException(400, "不支持的帧类型")


@app.get("/api/simulation-videos/{id}")
def simulation_video_report(
    id: str, live: bool = False, user=Depends(current_user), db=Depends(db_session)
):
    job = scoped(db, Job, id, user)
    if job.kind not in {"video", "editor"}:
        raise HTTPException(409, "仿真结果尚未完成")
    job_dir = ROOT / f"artifacts/platform/jobs/{id}"
    is_live = False
    if job.status == "succeeded":
        report = read_json(job_dir / "video/video.json")
    elif live and job.status in {"queued", "running"}:
        is_live = True
        live_path = job_dir / "video/live-video.json"
        if not live_path.is_file():
            return {
                "id": id,
                "scene_id": job.payload["scene_id"],
                "live": True,
                "completed": 0,
                "total": 0,
                "videos": [],
            }
        report = read_json(live_path)
    else:
        raise HTTPException(409, "仿真结果尚未完成")
    from fire_modeling.video import playback_metadata

    live_suffix = "?live=1" if is_live else ""
    mask_suffix = "?kind=mask&live=1" if is_live else "?kind=mask"
    enriched = []
    for i, v in enumerate(report.get("videos", [])):
        if not v.get("timeline"):
            continue
        meta = playback_metadata(v)
        timeline = [
            {
                **row,
                "image_url": f"/api/simulation-videos/{id}/frames/{i}/{f_idx}{live_suffix}",
                "mask_url": f"/api/simulation-videos/{id}/frames/{i}/{f_idx}{mask_suffix}",
            }
            for f_idx, row in enumerate(meta["timeline"])
        ]
        enriched.append(
            {
                **meta,
                "timeline": timeline,
                "mp4_ready": bool(v.get("file")),
                "url": f"/api/simulation-videos/{id}/files/{i}",
            }
        )
    return {
        **report,
        "id": id,
        "scene_id": job.payload["scene_id"],
        "live": is_live,
        "videos": enriched,
    }


@app.get("/api/simulation-videos/{id}/frames/{video_index}/{frame_index}")
def simulation_video_frame(
    id: str,
    video_index: int,
    frame_index: int,
    kind: str = "image",
    live: bool = False,
    user=Depends(current_user),
    db=Depends(db_session),
):
    job = scoped(db, Job, id, user)
    if job.kind not in {"video", "editor"}:
        raise HTTPException(409, "仿真结果尚未完成")
    job_dir = ROOT / f"artifacts/platform/jobs/{id}"
    if job.status == "succeeded":
        report = read_json(job_dir / "video/video.json")
        cache_control = "private, max-age=3600"
    elif live and job.status in {"queued", "running"}:
        live_path = job_dir / "video/live-video.json"
        if not live_path.is_file():
            raise HTTPException(404, "帧尚未生成")
        report = read_json(live_path)
        cache_control = "private, max-age=60"
    else:
        raise HTTPException(409, "仿真结果尚未完成")
    if not 0 <= video_index < len(report.get("videos", [])):
        raise HTTPException(404, "视角不存在")
    timeline = report["videos"][video_index].get("timeline", [])
    if not 0 <= frame_index < len(timeline):
        raise HTTPException(404, "帧不存在")
    path = _resolve_video_frame_path(job_dir, timeline[frame_index], kind)
    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": cache_control},
    )


@app.get("/api/simulation-videos/{id}/files/{index}")
def simulation_video_file(id: str, index: int, user=Depends(current_user), db=Depends(db_session)):
    job = scoped(db, Job, id, user)
    if job.kind not in {"video", "editor"} or job.status != "succeeded":
        raise HTTPException(409, "仿真结果尚未完成")
    root = ROOT / f"artifacts/platform/jobs/{id}/video"
    report_path = root / "video.json"
    report = read_json(report_path)
    if not 0 <= index < len(report["videos"]):
        raise HTTPException(404, "视频不存在")
    item = report["videos"][index]
    if not item.get("file"):
        from fire_modeling.video import encode_video_file

        blender = os.environ.get("BLENDER_BIN") or os.environ.get("BLENDER_EXE") or "blender"
        try:
            encoded = encode_video_file(root, index, blender=blender)
        except (FileNotFoundError, subprocess.CalledProcessError, ValueError) as exc:
            raise HTTPException(
                503, f"按需生成 MP4 失败（请确认服务已配置 Blender 或 FFmpeg）：{exc}"
            ) from exc
        item.update(encoded)
        write_json(report_path, report)
    path = resolve_artifact(root, item["file"])
    if sha256(path) != item["sha256"]:
        raise HTTPException(409, "视频校验失败")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"{id}-{index}.mp4",
        content_disposition_type="inline",
    )


@app.post("/api/projects/{project}/simulations")
def create_simulation(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project, True, BUILDERS)
    from .scene_editor import assert_assets

    assert_assets(ROOT, project, data.get("config", {}).get("editor_scene"))
    config = simulation_config(data)
    return enqueue(
        db,
        project,
        user,
        {
            "name": str(data.get("name", "FDS物理仿真"))[:80],
            "config": config.to_dict(),
            "route": "physics",
            "enhance": False,
            "idempotency_key": data.get("idempotency_key", ""),
        },
        kind="simulation",
    )


@app.get("/api/projects/{project}/simulations")
def list_simulations(project: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project)
    rows = db.scalars(
        select(Job)
        .where(Job.project_id == project, Job.kind.in_(["simulation", "generate"]))
        .order_by(Job.created.desc())
        .limit(100)
    )
    return [
        job_view(j)
        for j in rows
        if j.payload.get("route") == "physics"
        and (
            j.kind == "simulation"
            or (ROOT / f"artifacts/platform/jobs/{j.id}/physics/web/simulation.json").is_file()
        )
    ]


def simulation_directory(id, user, db):
    job = scoped(db, Job, id, user)
    if job.kind not in {"simulation", "generate", "video"} or job.payload.get("route") != "physics":
        raise HTTPException(404, "这不是物理仿真任务")
    if job.status != "succeeded":
        raise HTTPException(409, "仿真结果尚未完成；请查看任务日志")
    return resolve_artifact(ROOT / "artifacts/platform/jobs", id + "/physics")


@app.get("/api/simulations/{id}")
def simulation_result(id: str, user=Depends(current_user), db=Depends(db_session)):
    directory = simulation_directory(id, user, db)
    report = load_simulation(directory)
    volume_path = directory / "volume/volume.json"
    volume = read_json(volume_path) if volume_path.is_file() else {}
    movement = [
        {"time_s": f["time_s"], "xyz_m": f["combustion_centroid_m"]}
        for f in volume.get("frames", [])
        if f.get("combustion_centroid_m")
    ]
    return {
        **report,
        "id": id,
        "combustion_movement": movement,
        "input_url": f"/api/simulations/{id}/input",
        "result_url": f"/api/simulations/{id}",
    }


@app.get("/api/simulations/{id}/input")
def simulation_input_download(id: str, user=Depends(current_user), db=Depends(db_session)):
    directory = simulation_directory(id, user, db)
    config = db.get(Job, id).payload["config"]
    return FileResponse(
        resolve_artifact(directory, config["scene_id"] + ".fds"),
        media_type="text/plain",
        filename=config["scene_id"] + ".fds",
    )


@app.get("/api/simulations/{id}/fields/{field}/frames/{frame}")
def simulation_frame(
    id: str, field: str, frame: int, user=Depends(current_user), db=Depends(db_session)
):
    directory = simulation_directory(id, user, db)
    if field not in FIELDS:
        raise HTTPException(404, "未知物理场")
    meta = next(f for f in load_simulation(directory)["fields"] if f["id"] == field)
    if not 0 <= frame < len(meta["frames"]):
        raise HTTPException(404, "时间帧不存在")
    entry = meta["frames"][frame]
    file = resolve_artifact(directory / "web", entry["file"])
    if sha256(file) != entry["sha256"]:
        raise HTTPException(409, "场数据校验失败，禁止显示被修改的结果")
    return FileResponse(file, media_type="application/json")


@app.get("/api/projects/{project}/versions")
def versions(project: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project)

    def version_view(version, route):
        row = {
            k: getattr(version, k) for k in ("id", "name", "run_id", "status", "result", "created")
        }
        if has_legacy_synthetic_holdout(version, route):
            row["result"] = {**version.result, "legacy_synthetic_holdout": True}
        return row

    return [
        version_view(version, route)
        for version, route in db.execute(
            select(Version, Run.route)
            .outerjoin(Run, Run.id == Version.run_id)
            .where(Version.project_id == project)
            .order_by(Version.created.desc())
        )
    ]


def has_legacy_synthetic_holdout(version, route):
    splits = version.result.get("splits") or {}
    return route == "physics" and bool(splits.get("val") or splits.get("test"))


@app.post("/api/projects/{project}/versions")
def publish_version(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project, True, BUILDERS)
    scene = data.get("scene")
    from .scene_versions import scene_version_inputs, split_preview

    if scene is None:
        run = scoped(db, Run, data.get("run_id", ""), user)
        if run.project_id != project:
            raise HTTPException(403, "批次不属于当前项目")
        approved = [sample for sample in sample_views(run) if sample["review_status"] == "approved"]
        batch_preview = {"count": len(approved), **split_preview(approved, run.route)}
        if data.get("preview") is True:
            return batch_preview
        if approved and batch_preview.get("split_error"):
            raise ValueError(batch_preview["split_error"])
    elif data.get("preview") is True:
        return scene_version_inputs(db, project, scene, data.get("route"))[2]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", str(data.get("name", ""))):
        raise ValueError("版本名只能包含字母、数字、点、横线和下划线")
    if not data.get("research_snapshot"):
        raise ValueError("当前仅允许明确确认的研究快照，不能冒充课程正式验收版本")
    if db.scalar(
        select(Version).where(Version.project_id == project, Version.name == data["name"])
    ):
        raise ValueError("版本名已经存在，旧版本不可覆盖")
    vid = uid()
    scene_selection = None
    if scene is not None:
        from fire_modeling.dataset import merge_runs

        with review_lock:
            runs, selections, scene_selection = scene_version_inputs(
                db, project, scene, data.get("route")
            )
            if scene_selection.get("split_error"):
                raise ValueError(scene_selection["split_error"])
            if data.get("expected_count", scene_selection["count"]) != scene_selection["count"]:
                raise ValueError("可发布张数已改变，请刷新预览后再发布")
            relative = f"artifacts/platform/scene-versions/{vid}"
            merge_runs(list(selections), ROOT / relative, selections=selections)
        anchor = next(iter(runs))
        run = Run(
            id=vid,
            project_id=project,
            name=data["name"],
            relative_path=relative,
            route=data["route"],
        )
    else:
        anchor = run.id
    row = Version(id=vid, project_id=project, name=data["name"], run_id=anchor)
    db.add(row)
    db.commit()

    def settle(status: str, result):
        # 独立会话＋先取局部 id：长发布期间客户端断开会使请求会话与 ORM 实例失效，避免状态永远停在 staging
        with Session() as fresh:
            target = fresh.get(Version, vid)
            if target:
                target.status = status
                target.result = result
                fresh.commit()

    try:
        result = dvc_publish(run, vid, row.name)
        if scene_selection is not None:
            result["scene_selection"] = scene_selection
        settle("published", result)
        with Session() as fresh:
            audit(
                fresh,
                project,
                user.username,
                "发布DVC研究快照",
                version=vid,
                commit=result["commit"],
            )
            fresh.commit()
        return {"id": vid, "status": "published", "result": result}
    except Exception as exc:
        settle("failed", {"error": str(exc)})
        raise RuntimeError(str(exc)) from exc


@app.get("/api/versions/{id}/download")
def download(id: str, user=Depends(current_user), db=Depends(db_session)):
    row = scoped(db, Version, id, user)
    if row.status != "published":
        raise HTTPException(409, "版本尚未发布成功")
    run = db.get(Run, row.run_id)
    if run and has_legacy_synthetic_holdout(row, run.route):
        raise HTTPException(409, "历史版本包含合成验证图或测试图，请重新发布为合成训练包")
    return FileResponse(
        ROOT / f"artifacts/platform/archives/{row.id}.zip", filename=f"{row.name}-COCO-YOLO.zip"
    )


@app.delete("/api/versions/{id}")
def delete_version(id: str, user=Depends(current_user), db=Depends(db_session)):
    row = scoped(db, Version, id, user, True, BUILDERS)
    if row.status == "staging":
        raise HTTPException(409, "版本正在发布打包中，请稍后再试")
    project = row.project_id
    version_name = row.name
    archive = ROOT / f"artifacts/platform/archives/{row.id}.zip"
    db.delete(row)
    audit(db, project, user.username, "删除数据版本", version=id, name=version_name)
    db.commit()
    if archive.exists():
        archive.unlink(missing_ok=True)
    return {"deleted": True, "id": id}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _upload_limits() -> dict[str, int]:
    return {
        "local_zip_mb": _env_int("AI07_MAX_LOCAL_ZIP_MB", 2048),
        "remote_zip_mb": _env_int("AI07_MAX_REMOTE_ZIP_MB", 95),
        "coco_zip_mb": _env_int("AI07_MAX_COCO_ZIP_MB", 2048),
        "unpack_mb": _env_int("AI07_MAX_UNPACK_MB", 4096),
        "max_files": _env_int("AI07_MAX_IMPORT_FILES", 10000),
        "chunk_mb": _env_int("AI07_UPLOAD_CHUNK_MB", 8),
    }


def _is_local_import(request: Request) -> bool:
    loopback = {"localhost", "127.0.0.1", "::1"}
    forwarded_host = request.headers.get("x-forwarded-host")
    return request.url.hostname in loopback and (
        not forwarded_host or urlsplit("//" + forwarded_host).hostname in loopback
    )


def _chunk_dir(upload_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", upload_id):
        raise ValueError("非法的上传会话 ID")
    chunks_root = (ROOT / "artifacts/platform/imports/chunks").resolve()
    target = (chunks_root / upload_id).resolve()
    if not target.is_relative_to(chunks_root):
        raise ValueError("非法的上传会话路径")
    return target


def _extract_and_import_zip(
    zip_source,
    base: Path,
    id: str,
    filename: str,
    file_size: int | None,
    url: str,
    note: str,
    local_import: bool,
    limits: dict[str, int],
) -> tuple[dict, str, str, str, str]:
    unpack = base / "unpack"
    unpack.mkdir(parents=True, exist_ok=True)
    max_unpack_bytes = limits["unpack_mb"] * 1024 * 1024
    max_files = limits["max_files"]
    with zipfile.ZipFile(zip_source) as z:
        infos = z.infolist()
        if sum(i.file_size for i in infos) > max_unpack_bytes or len(infos) > max_files:
            raise ValueError("解压尺寸或文件数量超出限制")
        unpack_root = unpack.resolve()
        for item in infos:
            dest = (unpack / item.filename.replace("\\", "/")).resolve()
            if not dest.is_relative_to(unpack_root) or item.flag_bits & 1:
                raise ValueError("压缩包包含非法路径或加密文件")
            if item.is_dir():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(item) as source, dest.open("xb") as target:
                shutil.copyfileobj(source, target)
    run_name = (filename or "")[:80] or "真实数据导入"
    if (unpack / "coco.json").is_file():
        coco_limit = (
            limits["coco_zip_mb"]
            if local_import
            else min(limits["coco_zip_mb"], limits["remote_zip_mb"])
        )
        if file_size is not None and file_size > coco_limit * 1024 * 1024:
            raise ValueError(f"COCO ZIP 不超过 {coco_limit} MB")
        if not url or not note:
            raise ValueError("上传 COCO ZIP 时请填写原始来源链接和授权说明")
        import_format = "coco"
        report = import_coco(
            unpack / "images",
            unpack / "coco.json",
            base / "dataset",
            "real_" + id,
            url,
            note,
        )
    elif any(unpack.rglob("coco.json")):
        raise ValueError("COCO ZIP 的 coco.json 与 images 目录需位于压缩包根目录")
    else:
        if not local_import:
            raise HTTPException(403, "私有图片 ZIP 请在本机平台导入")
        import_format = "image_zip"
        url = url or f"本地图片 ZIP · {run_name}"
        note = note or "本地私有数据"
        report = import_unlabeled_images(unpack, base / "dataset", "real_" + id, url, note)
    return report, run_name, url, note, import_format


def _assemble_and_import_chunks(
    stage_dir: Path,
    meta: dict,
    base: Path,
    id: str,
    local_import: bool,
    limits: dict[str, int],
) -> tuple[dict, str, str, str, str]:
    archive = base / "archive.zip"
    base.mkdir(parents=True, exist_ok=True)
    written = 0
    with archive.open("wb") as out:
        for index in range(meta["total_chunks"]):
            part = stage_dir / f"chunk_{index:06d}.bin"
            if not part.is_file():
                raise ValueError(f"缺少分片 {index + 1}/{meta['total_chunks']}，请重试上传")
            with part.open("rb") as src:
                while buf := src.read(1024 * 1024):
                    out.write(buf)
                    written += len(buf)
    if written != meta["total_size"]:
        raise ValueError("合并后的压缩包大小与预期不一致，请重新上传")
    try:
        return _extract_and_import_zip(
            archive,
            base,
            id,
            meta["filename"],
            meta["total_size"],
            meta.get("source_url", ""),
            meta.get("license_note", ""),
            local_import,
            limits,
        )
    finally:
        archive.unlink(missing_ok=True)


def _record_imported_run(
    db,
    project: str,
    user,
    id: str,
    base: Path,
    run_name: str,
    report: dict,
    url: str,
    note: str,
    import_format: str,
    scene_type: str,
    sampling=None,
) -> dict:
    if scene_type:
        write_json(base / "dataset" / "real-scene-catalog.json", {"real_scene": scene_type})
    run = Run(
        id=id,
        project_id=project,
        name=run_name or "真实数据链接导入",
        relative_path=(base / "dataset").relative_to(ROOT).as_posix(),
        route="real",
    )
    detail = {
        "count": report["samples"],
        "source": url,
        "license": note or "未登记（链接导入）",
        "import_format": import_format,
    }
    if scene_type:
        detail["real_scene"] = scene_type
    if sampling:
        detail["sampling"] = sampling
    db.add(run)
    audit(db, project, user.username, "导入真实数据", **detail)
    db.commit()
    return {**run_view(run), "sampling": sampling}


@app.post("/api/projects/{project}/import-coco")
async def upload_coco(
    project: str,
    request: Request,
    file: UploadFile | None = File(None),
    source_url: str = Form(""),
    license_note: str = Form(""),
    real_scene: str = Form(""),
    user=Depends(current_user),
    db=Depends(db_session),
):
    access(db, user, project, True, BUILDERS)
    import asyncio
    from . import remote_import

    url = source_url.strip()
    note = license_note.strip()
    scene_type = real_scene.strip()
    if scene_type not in ("", "aerial", "indoor", "multiple", "outdoor", "negative"):
        raise ValueError("真实场景类型不合法")
    has_file = bool(file and (file.filename or "").strip())
    run_name = None
    sampling = None
    import_format = "coco"
    local_import = _is_local_import(request)
    limits = _upload_limits()
    if has_file:
        limit = limits["local_zip_mb"] if local_import else limits["remote_zip_mb"]
        if file.size is not None and file.size > limit * 1024 * 1024:
            raise ValueError(f"单个 ZIP 不超过 {limit} MB")
    elif not url:
        raise ValueError("请选择 ZIP 或填写数据集链接（二选一）")
    id = uid()
    base = ROOT / "artifacts/platform/imports" / id
    unpack = base / "unpack"
    unpack.mkdir(parents=True)
    try:
        if has_file:
            report, run_name, url, note, import_format = await asyncio.to_thread(
                _extract_and_import_zip,
                file.file,
                base,
                id,
                file.filename or "",
                file.size,
                url,
                note,
                local_import,
                limits,
            )
        else:
            resolved, archive, run_name = await asyncio.to_thread(
                remote_import.fetch_remote_archive, url, base
            )
            try:
                sampling = remote_import.store_coco_subset(archive, unpack)
            finally:
                try:
                    archive.unlink()
                except OSError:
                    pass
            report = await asyncio.to_thread(
                import_coco,
                unpack / "images",
                unpack / "coco.json",
                base / "dataset",
                "real_" + id,
                url,
                note or "未登记授权（链接导入未填写，发布前请补齐）",
            )
    except Exception as exc:
        if base.resolve().is_relative_to((ROOT / "artifacts/platform/imports").resolve()):
            shutil.rmtree(base, ignore_errors=True)
        if isinstance(exc, (zipfile.BadZipFile, KeyError, OSError)):
            raise ValueError("无法读取 ZIP 或其内容，请检查压缩包格式与文件") from exc
        raise
    return _record_imported_run(
        db,
        project,
        user,
        id,
        base,
        run_name,
        report,
        url,
        note,
        import_format,
        scene_type,
        sampling,
    )


@app.post("/api/projects/{project}/import-coco/init")
async def init_chunked_import(
    project: str,
    request: Request,
    payload: dict,
    user=Depends(current_user),
    db=Depends(db_session),
):
    access(db, user, project, True, BUILDERS)
    limits = _upload_limits()
    local_import = _is_local_import(request)
    filename = str(payload.get("filename") or "").strip()
    if not filename.lower().endswith(".zip"):
        raise ValueError("请上传 .zip 格式压缩包")
    try:
        total_size = int(payload.get("total_size") or 0)
        chunk_size = int(payload.get("chunk_size") or limits["chunk_mb"] * 1024 * 1024)
        total_chunks = int(payload.get("total_chunks") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("分片参数不合法") from exc
    max_mb = limits["local_zip_mb"] if local_import else limits["remote_zip_mb"]
    max_chunk_bytes = limits["chunk_mb"] * 1024 * 1024
    if total_size <= 0 or total_size > max_mb * 1024 * 1024:
        raise ValueError(f"单个 ZIP 大小须在 1 字节至 {max_mb} MB 之间")
    if chunk_size <= 0 or chunk_size > max_chunk_bytes:
        raise ValueError(f"分片大小须在 1 字节至 {limits['chunk_mb']} MB 之间")
    if total_chunks != math.ceil(total_size / chunk_size):
        raise ValueError("分片总数与文件大小不匹配")
    scene_type = str(payload.get("real_scene") or "").strip()
    if scene_type not in ("", "aerial", "indoor", "multiple", "outdoor", "negative"):
        raise ValueError("真实场景类型不合法")
    url = str(payload.get("source_url") or "").strip()
    note = str(payload.get("license_note") or "").strip()
    fingerprint = f"{project}:{user.username}:{filename}:{total_size}:{chunk_size}"
    upload_id = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:24]
    stage_dir = _chunk_dir(upload_id)
    stage_dir.mkdir(parents=True, exist_ok=True)
    meta_path = stage_dir / "meta.json"
    uploaded_chunks: list[int] = []
    if meta_path.is_file():
        existing = read_json(meta_path)
        if (
            existing.get("project") == project
            and existing.get("username") == user.username
            and existing.get("total_size") == total_size
            and existing.get("chunk_size") == chunk_size
            and existing.get("total_chunks") == total_chunks
        ):
            for index in range(total_chunks):
                part = stage_dir / f"chunk_{index:06d}.bin"
                expected_len = (
                    chunk_size if index < total_chunks - 1 else total_size - index * chunk_size
                )
                if part.is_file() and part.stat().st_size == expected_len:
                    uploaded_chunks.append(index)
        else:
            shutil.rmtree(stage_dir, ignore_errors=True)
            stage_dir.mkdir(parents=True, exist_ok=True)
    write_json(
        meta_path,
        {
            "upload_id": upload_id,
            "project": project,
            "username": user.username,
            "filename": filename[:120],
            "total_size": total_size,
            "chunk_size": chunk_size,
            "total_chunks": total_chunks,
            "source_url": url,
            "license_note": note,
            "real_scene": scene_type,
        },
    )
    return {
        "upload_id": upload_id,
        "chunk_size": chunk_size,
        "total_chunks": total_chunks,
        "uploaded_chunks": uploaded_chunks,
    }


@app.put("/api/projects/{project}/import-coco/chunks/{upload_id}/{chunk_index}")
async def upload_import_chunk(
    project: str,
    upload_id: str,
    chunk_index: int,
    request: Request,
    user=Depends(current_user),
    db=Depends(db_session),
):
    access(db, user, project, True, BUILDERS)
    stage_dir = _chunk_dir(upload_id)
    meta_path = stage_dir / "meta.json"
    if not meta_path.is_file():
        raise HTTPException(404, "上传会话不存在或已过期")
    meta = read_json(meta_path)
    if meta.get("project") != project or meta.get("username") != user.username:
        raise HTTPException(403, "无权操作该上传会话")
    total_chunks = int(meta["total_chunks"])
    if chunk_index < 0 or chunk_index >= total_chunks:
        raise ValueError("分片索引超出范围")
    expected_len = (
        int(meta["chunk_size"])
        if chunk_index < total_chunks - 1
        else int(meta["total_size"]) - chunk_index * int(meta["chunk_size"])
    )
    body = await request.body()
    if len(body) != expected_len:
        raise ValueError(f"分片大小不匹配（期望 {expected_len} 字节，实际 {len(body)} 字节）")
    tmp = stage_dir / f"chunk_{chunk_index:06d}.part"
    final = stage_dir / f"chunk_{chunk_index:06d}.bin"
    tmp.write_bytes(body)
    os.replace(tmp, final)
    return {"upload_id": upload_id, "chunk_index": chunk_index, "received_bytes": len(body)}


@app.post("/api/projects/{project}/import-coco/complete/{upload_id}")
async def complete_chunked_import(
    project: str,
    upload_id: str,
    request: Request,
    user=Depends(current_user),
    db=Depends(db_session),
):
    access(db, user, project, True, BUILDERS)
    import asyncio

    stage_dir = _chunk_dir(upload_id)
    meta_path = stage_dir / "meta.json"
    if not meta_path.is_file():
        raise HTTPException(404, "上传会话不存在或已过期")
    meta = read_json(meta_path)
    if meta.get("project") != project or meta.get("username") != user.username:
        raise HTTPException(403, "无权操作该上传会话")
    local_import = _is_local_import(request)
    limits = _upload_limits()
    id = uid()
    base = ROOT / "artifacts/platform/imports" / id
    try:
        report, run_name, url, note, import_format = await asyncio.to_thread(
            _assemble_and_import_chunks, stage_dir, meta, base, id, local_import, limits
        )
    except Exception as exc:
        if base.resolve().is_relative_to((ROOT / "artifacts/platform/imports").resolve()):
            shutil.rmtree(base, ignore_errors=True)
        if isinstance(exc, (zipfile.BadZipFile, KeyError, OSError)):
            raise ValueError("无法读取 ZIP 或其内容，请检查压缩包格式与文件") from exc
        raise
    shutil.rmtree(stage_dir, ignore_errors=True)
    return _record_imported_run(
        db,
        project,
        user,
        id,
        base,
        run_name,
        report,
        url,
        note,
        import_format,
        meta.get("real_scene", ""),
        None,
    )


@app.delete("/api/projects/{project}/import-coco/chunks/{upload_id}")
async def cancel_chunked_import(
    project: str,
    upload_id: str,
    user=Depends(current_user),
    db=Depends(db_session),
):
    access(db, user, project, True, BUILDERS)
    stage_dir = _chunk_dir(upload_id)
    meta_path = stage_dir / "meta.json"
    if meta_path.is_file():
        meta = read_json(meta_path)
        if meta.get("project") != project or meta.get("username") != user.username:
            raise HTTPException(403, "无权操作该上传会话")
    shutil.rmtree(stage_dir, ignore_errors=True)
    return {"deleted": True, "upload_id": upload_id}


@app.get("/api/projects/{project}/experiments")
def experiments(project: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project)
    query = (
        select(Experiment, Job.payload)
        .outerjoin(
            Job,
            (Job.id == Experiment.id)
            & (Job.project_id == Experiment.project_id)
            & (Experiment.kind == "detector-pair"),
        )
        .where(Experiment.project_id == project)
        .order_by(Experiment.created.desc())
    )
    records = []
    for experiment, payload in db.execute(query):
        record = {k: getattr(experiment, k) for k in ("id", "kind", "result", "created")}
        if payload is not None:
            record["data_versions"] = {
                side: {
                    "id": payload.get(f"{side}_version"),
                    "name": payload.get(f"{side}_version_name"),
                }
                for side in ("real", "synthetic")
            }
        records.append(record)
    return records


@app.post("/api/projects/{project}/experiments")
def evaluate(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project, True, BUILDERS)
    kind = data.get("kind")
    if kind == "physical":
        require(data, "reference", "prediction")
        result = physical_error(data["reference"], data["prediction"])
    elif kind == "flame-motion":
        from .references import owned, load_snapshot
        from fire_modeling.motion_evaluation import motion_error
        from fire_modeling.synthesis_contracts import fingerprint

        require(
            data,
            "reference_id",
            "group_id",
            "job_id",
            "viewpoint",
            "real_track",
            "synthetic_track",
            "max_gap_s",
        )
        reference = owned(db, project, data["reference_id"], user)
        intent = "acceptance" if reference.purpose == "holdout" else "calibration"
        if data.get("intent") != intent or data["group_id"] not in reference.snapshot["groups"]:
            raise ValueError("请选择用途一致、属于冻结参照的真实事件")
        load_snapshot(reference)
        job = scoped(db, Job, data["job_id"], user)
        viewpoint = data["viewpoint"]
        if job.project_id != project or job.kind != "video" or job.status != "succeeded":
            raise ValueError("请选择同项目已完成的 FDS 视频作业及实际机位")
        video_report = simulation_video_report(job.id, user=user, db=db)
        video = next(
            (item for item in video_report["videos"] if item["viewpoint"] == viewpoint), None
        )
        if video is None:
            raise ValueError("该作业没有所选机位")
        result = motion_error(data["real_track"], data["synthetic_track"], data["max_gap_s"])
        result.update(
            reference_id=reference.id,
            reference_name=reference.name,
            reference_sha256=reference.snapshot["sha256"],
            group_id=data["group_id"],
            job_id=job.id,
            viewpoint=viewpoint,
            intent=intent,
            video_url=video["url"],
            video_sha256=video["sha256"],
            track_sha256={
                side: fingerprint(data[side + "_track"]) for side in ("real", "synthetic")
            },
            conditions=reference.snapshot["conditions"],
        )
    elif kind == "detection":
        require(data, "truth", "predictions")
        result = detection_metrics(data["truth"], data["predictions"])
    elif kind == "fid":
        require(data, "real_run", "synthetic_run")
        real = scoped(db, Run, data["real_run"], user)
        synthetic = scoped(db, Run, data["synthetic_run"], user)
        if real.project_id != project or synthetic.project_id != project or real.id == synthetic.id:
            raise ValueError("需选择当前项目内不同的真实/合成批次")
        if real.route != "real":
            raise ValueError("真实参照必须是已登记来源和授权的真实导入数据")
        if synthetic.route != "physics":
            raise ValueError("合成参照必须来自物理/扩散合成批次；程序预览不能用于 FID")
        # Freeze only human-approved, structurally valid images so the legacy
        # entry cannot evaluate un-reviewed files directly from the run directory.
        from fire_modeling.evaluation_data import freeze_reviewed

        evaluation_id = uid()
        relative = f"artifacts/platform/evaluation-inputs/{evaluation_id}"
        base = ROOT / relative
        with review_lock:
            frozen_real = freeze_reviewed(root_for(real), base / "real")
            frozen_synthetic = freeze_reviewed(root_for(synthetic), base / "synthetic")
        payload = {
            **data,
            "real_path": relative + "/real/images",
            "synthetic_path": relative + "/synthetic/images",
            "evaluation_snapshot": {
                "real_run": real.id,
                "real_run_name": real.name,
                "synthetic_run": synthetic.id,
                "synthetic_run_name": synthetic.name,
                "view": "whole",
                "review_gate": True,
                "real_snapshot_sha256": sha256(base / "real/snapshot.json"),
                "synthetic_snapshot_sha256": sha256(base / "synthetic/snapshot.json"),
                "counts": {
                    "real": len(frozen_real["samples"]),
                    "synthetic": len(frozen_synthetic["samples"]),
                },
            },
            "idempotency_key": uid(),
        }
        audit(
            db,
            project,
            user.username,
            "冻结FID评价输入",
            real_run=real.id,
            synthetic_run=synthetic.id,
            evaluation=evaluation_id,
        )
        return enqueue(db, project, user, payload, "fid")
    else:
        raise ValueError("请选择物理误差、走势、检测或 FID 评价")
    row = Experiment(id=uid(), project_id=project, kind=kind, result=result)
    db.add(row)
    audit(db, project, user.username, "计算评价指标", kind=kind)
    db.commit()
    return {"id": row.id, "kind": kind, "result": result}


@app.get("/api/projects/{project}/engineering")
def engineering_view(project: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project)
    return engineering(db, project)


@app.get("/api/projects/{project}/events")
def events(project: str, user=Depends(current_user), db=Depends(db_session)):
    access(db, user, project)
    return [
        {k: getattr(e, k) for k in ("id", "actor", "action", "detail", "created")}
        for e in db.scalars(
            select(Event)
            .where(Event.project_id == project)
            .order_by(Event.created.desc())
            .limit(80)
        )
    ]


@app.get("/api/label-studio/launch")
def launch_label_studio(
    request: Request,
    run_id: str | None = None,
    user=Depends(current_user),
    db=Depends(db_session),
):
    if require_login_enabled() and not user:
        raise HTTPException(401, "请先登录工作台")
    if user and normalize_role(user.role) not in REVIEWERS:
        raise HTTPException(403, "当前角色无权访问标注工具")
    target_path = "/"
    if run_id:
        run = scoped(db, Run, run_id, user)
        link = db.get(Link, run.id)
        if link and link.value.get("project_id"):
            target_path = f"/projects/{link.value['project_id']}/data"
    cookies = label_login_cookies(db)
    destination = label_public_url(db, request.headers.get("host")).rstrip("/") + target_path
    response = RedirectResponse(destination, status_code=302)
    response.headers["Cache-Control"] = "no-store"
    for name, value in cookies.items():
        if value:
            response.set_cookie(
                name,
                value,
                httponly=(name == "sessionid"),
                samesite="lax",
                path="/",
            )
    return response


@app.get("/api/settings")
def settings(request: Request, user=Depends(current_user), db=Depends(db_session)):
    config = label_config(db)
    worker = db.get(Setting, "worker_heartbeat")
    connected = bool(worker and time.time() - worker.value.get("at", 0) < 30)
    creds = label_credentials()
    label_info = {
        "url": config.get("url"),
        "public_url": label_public_url(db, request.headers.get("host")),
        "service_username": creds["username"],
        "configured": bool(config.get("token")),
    }
    return {
        "database": "PostgreSQL" if engine.dialect.name == "postgresql" else "SQLite（本地开发）",
        "worker": {"online": connected, "last_seen": worker.value.get("at") if worker else None},
        "label_studio": label_info,
        "stacks": [
            {"name": n, "purpose": p, "status": s}
            for n, p, s in [
                ("FDS", "工况与物理场求解", "worker" if connected else "offline"),
                ("Blender", "多场景渲染与候选掩膜", "worker" if connected else "offline"),
                ("Stable Diffusion", "SD1.5外观增强", "worker" if connected else "offline"),
                (
                    "Label Studio",
                    "人工标注与任务同步",
                    "ready" if config.get("token") else "configure",
                ),
                ("DVC", "不可变快照与版本导出", "ready"),
                ("Web", "统一操作与证据追溯", "ready"),
            ]
        ],
        "metrics_url": "/metrics",
        "docs_url": "/docs",
        "monitoring": {"prometheus": "http://localhost:9090", "grafana": "http://localhost:3001"},
        "upload_limits": _upload_limits(),
    }


@app.get("/api/settings/label-studio/credentials")
def label_studio_credentials(
    response: Response, user=Depends(current_user), db=Depends(db_session)
):
    if not user or normalize_role(user.role) not in ADMIN_ROLES:
        raise HTTPException(403, "仅管理员可以查看服务凭据")
    response.headers["Cache-Control"] = "no-store"
    config = label_config(db)
    creds = label_credentials()
    return {
        "username": creds["username"],
        "password": creds["password"],
        "token": config.get("token", ""),
    }


@app.post("/api/settings/label-studio")
def save_label(data: dict, user=Depends(current_user), db=Depends(db_session)):
    if not user or normalize_role(user.role) not in ADMIN_ROLES:
        raise HTTPException(403, "仅管理员可以配置外部集成")
    url = str(data.get("url", "")).rstrip("/")
    # Service configuration is local-only; public SSRF destinations are not accepted.
    if not re.fullmatch(r"http://(localhost|127\.0\.0\.1|annotation-platform)(:\d{2,5})?", url):
        raise ValueError("仅支持本机或Compose内Label Studio地址")
    row = db.get(Setting, "label_studio")
    value = {
        "url": url,
        "token": str(data.get("token", "")),
        "auth_type": data.get("auth_type", "Token"),
    }
    if value["auth_type"] not in {"Token", "Bearer"}:
        raise ValueError("认证类型不合法")
    if row:
        row.value = value
    else:
        db.add(Setting(key="label_studio", value=value))
    db.commit()
    return {"configured": bool(value["token"])}


@app.get("/api/documents")
def documents(path: str):
    allowed = {
        "SRS.md",
        "docs/design/软件设计规格说明书.md",
        "docs/design/软件设计与低成本实施方案.md",
        "docs/design/10_ER全局联系.png",
        "docs/design/02_系统架构.png",
        "docs/统一火焰链路.md",
        "docs/统一平台使用与部署.md",
        "docs/开源参考与实现映射.md",
        "docs/火焰仿真接入.md",
        "docs/FirePhantom接入与能力核对.md",
        "docs/平台测试计划与报告.md",
        "artifacts/platform/verification.json",
    }
    if path not in allowed or not (ROOT / path).is_file():
        raise HTTPException(404, "文档不存在")
    return FileResponse(ROOT / path)


def worker_auth(request):
    expected = os.getenv("AI07_WORKER_KEY") or (STATE / "worker.key").read_text(encoding="utf-8")
    if not hmac.compare_digest(request.headers.get("x-worker-key", ""), expected):
        raise HTTPException(403, "工作进程认证失败")


@app.post("/api/internal/claim")
def claim(request: Request, db=Depends(db_session)):
    worker_auth(request)
    for interrupted in db.scalars(
        select(Job).where(Job.status == "running", Job.updated < time.time() - 90)
    ):
        interrupted.status = "interrupted"
        interrupted.stage = "interrupted"
        interrupted.result = {
            **(interrupted.result or {}),
            "error": "工作进程失联超过90秒，任务已中断；请在任务中心重试",
        }
        interrupted.log += "\n租约心跳已超时；终止本次记录，需手动重试。"
    heart = db.get(Setting, "worker_heartbeat")
    if heart:
        heart.value = {"at": time.time()}
    else:
        db.add(Setting(key="worker_heartbeat", value={"at": time.time()}))
    # PostgreSQL workers skip rows leased by other workers; SQLite uses atomic CAS.
    query = select(Job).where(claimable_job).order_by(Job.created).limit(1)
    if engine.dialect.name == "postgresql":
        query = query.with_for_update(skip_locked=True)
    row = db.scalar(query)
    if not row:
        db.commit()
        return None
    lease = uid()
    result = db.execute(
        update(Job)
        .where(Job.id == row.id, Job.status == "queued")
        .values(status="running", stage="preparing", lease=lease, updated=time.time())
    )
    if not result.rowcount:
        db.rollback()
        return None
    db.commit()
    db.refresh(row)
    return {**job_view(row), "lease": lease}


@app.post("/api/internal/jobs/{id}")
def worker_update(id: str, data: dict, request: Request, db=Depends(db_session)):
    worker_auth(request)
    row = db.get(Job, id)
    if (
        not row
        or not hmac.compare_digest(row.lease, str(data.get("lease", "")))
        or row.status != "running"
    ):
        raise HTTPException(409, "任务租约已失效")
    row.updated = time.time()
    if "log" in data:
        row.log = (row.log + str(data["log"]))[-80000:]
    if "stage" in data:
        row.stage = str(data["stage"])[:40]
    heart = db.get(Setting, "worker_heartbeat")
    if heart:
        heart.value = {"at": time.time()}
    status = data.get("status")
    if status:
        if status not in {"succeeded", "failed", "cancelled"}:
            raise ValueError("非法终态")
        if (
            status == "succeeded"
            and row.cancel_requested
            and (
                row.payload.get("batch_calibration_next")
                or row.payload.get("plan", {}).get("batch_calibration")
            )
        ):
            status = "cancelled"
        row.status = status
        row.stage = status
        row.result = data.get("result", {})
        if status == "succeeded" and row.kind == "synthesis":
            from fire_modeling.synthesis_pipeline import validate_synthesis
            from fire_modeling.synthesis_contracts import preview_only

            counts = validate_synthesis(ROOT / f"artifacts/platform/jobs/{row.id}", row.payload)
            row.result = {
                **row.result,
                "samples": counts["raw"] + counts["augmented"],
                "synthesis_counts": counts,
            }
            if row.payload["plan"].get("batch_calibration"):
                from .batch_calibration import finish_trial

                finish_trial(db, row, ROOT / f"artifacts/platform/jobs/{row.id}")
            if not preview_only(row.payload["plan"]):
                relative = f"artifacts/platform/jobs/{row.id}/" + (
                    "enhanced" if row.payload["enhance"] else "render"
                )
                run = Run(
                    id=row.id,
                    project_id=row.project_id,
                    name=row.payload["name"],
                    relative_path=relative,
                    route="physics",
                )
                db.add(run)
                row.result["run_id"] = run.id
        elif status == "succeeded" and row.kind in {"generate", "editor"}:
            relative = f"artifacts/platform/jobs/{row.id}/" + (
                "enhanced"
                if row.payload.get("enhance") and row.payload["route"] == "physics"
                else "render"
            )
            if not (ROOT / relative / "manifest.json").is_file():
                raise ValueError("产物清单不存在，禁止标记成功")
            manifest = read_json(ROOT / relative / "manifest.json")
            if manifest.get("status") != "success_candidates_only":
                raise ValueError("产物未完整生成")
            if row.payload.get("pipeline_schema") == "fds-volume-v1":
                from fire_modeling.volume import validate_volume_run

                validate_volume_run(ROOT / relative, row.payload["config"])
            run = Run(
                id=row.id,
                project_id=row.project_id,
                name=row.payload.get("name") or row.payload["config"]["scene_id"],
                relative_path=relative,
                route=row.payload["route"],
            )
            db.add(run)
            row.result = {**row.result, "run_id": run.id, "samples": len(manifest["samples"])}
            if manifest.get("rejected_enhancements"):
                row.result["rejected_enhancements"] = len(manifest["rejected_enhancements"])
            if (ROOT / f"artifacts/platform/jobs/{row.id}/physics/web/simulation.json").is_file():
                row.result["simulation_url"] = f"/api/simulations/{row.id}"
        elif status == "succeeded" and row.kind == "video":
            from fire_modeling.video import validate_video

            video = validate_video(
                ROOT / f"artifacts/platform/jobs/{row.id}", row.payload["config"]
            )
            row.result = {
                **row.result,
                "video_url": f"/api/simulation-videos/{row.id}",
                "simulation_url": f"/api/simulations/{row.id}",
                "videos": len(video["videos"]),
            }
            relative = f"artifacts/platform/jobs/{row.id}/video"
            if (ROOT / relative / "manifest.json").is_file():
                manifest = read_json(ROOT / relative / "manifest.json")
                db.add(
                    Run(
                        id=row.id,
                        project_id=row.project_id,
                        name=row.payload["name"],
                        relative_path=relative,
                        route="physics",
                    )
                )
                row.result.update(run_id=row.id, samples=len(manifest["samples"]))
        elif status == "succeeded" and row.kind == "fid":
            row.result = {
                **row.result,
                "evaluation_snapshot": row.payload.get("evaluation_snapshot", {}),
            }
            db.add(Experiment(id=uid(), project_id=row.project_id, kind="fid", result=row.result))
        elif status == "succeeded" and row.kind == "detector-pair":
            from fire_modeling.evaluation_data import validate_pair_report

            expected = row.payload.get("synthetic_groups")
            if (
                expected is not None
                and row.result.get("lineage", {}).get("synthetic_groups") != expected
            ):
                row.status = row.stage = "failed"
                row.result = {"error": "实际合成工况采样与提交预览不一致，请更新工作进程后重试"}
            else:
                validate_pair_report(row.result)
                db.add(
                    Experiment(
                        id=row.id,
                        project_id=row.project_id,
                        kind="detector-pair",
                        result=row.result,
                    )
                )
        elif status == "succeeded" and row.kind == "detector-inference":
            from fire_modeling.batch_detection import REPORT, validate_report

            directory = ROOT / f"artifacts/platform/jobs/{row.id}"
            report = validate_report(ROOT, row.payload, directory)
            row.result = {
                **row.result,
                "report_sha256": sha256(directory / REPORT),
                "samples": len(report["samples"]),
                "detected_images": report["detected_images"],
            }
            if row.payload.get("batch_calibration_next"):
                from .batch_calibration import finish_detection

                finish_detection(db, row, report)
        elif status == "succeeded" and row.kind == "simulation":
            directory = ROOT / f"artifacts/platform/jobs/{row.id}/physics"
            if not (directory / "web/simulation.json").is_file():
                raise ValueError("FDS物理场结果不存在，禁止标记成功")
            report = load_simulation(directory)
            execution = read_json(directory / "execution.json")
            if execution.get("status") != "success":
                raise ValueError("FDS求解未成功")
            if float(execution.get("last_time_s", 0)) < row.payload["config"]["duration_s"] - 0.11:
                raise ValueError("FDS结果未覆盖配置时长")
            for field in report["fields"]:
                if not field["frames"]:
                    raise ValueError("物理场没有输出时间帧")
                for entry in field["frames"]:
                    if (
                        sha256(resolve_artifact(directory / "web", entry["file"]))
                        != entry["sha256"]
                    ):
                        raise ValueError("物理场文件校验失败")
            for source in report.get("sources", []):
                if sha256(resolve_artifact(directory, source["file"])) != source["sha256"]:
                    raise ValueError("原始求解结果校验失败")
            row.result = {
                **row.result,
                "simulation_url": f"/api/simulations/{row.id}",
                "fields": [f["id"] for f in report["fields"]],
                "solver_revision": report.get("solver_revision"),
            }
        audit(db, row.project_id, "worker", "任务结束", job=row.id, status=status)
    db.commit()
    return {"cancel_requested": row.cancel_requested}


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "uptime_s": round(time.time() - started),
        "database": engine.dialect.name,
    }


@app.get("/metrics", response_class=PlainTextResponse)
def metrics(db=Depends(db_session)):
    lines = [
        "# TYPE ai07_http_requests_total counter",
        f"ai07_http_requests_total {REQUESTS['total']}",
        "# TYPE ai07_http_errors_total counter",
        f"ai07_http_errors_total {REQUESTS['errors']}",
        "# TYPE ai07_uptime_seconds gauge",
        f"ai07_uptime_seconds {time.time() - started:.2f}",
    ]
    for status, count in db.execute(select(Job.status, func.count()).group_by(Job.status)):
        lines.append(f'ai07_jobs{{status="{status}"}} {count}')
    return "\n".join(lines) + "\n"


def register_routers():
    """Register routers after the base application and its dependencies are defined."""
    from . import batch_calibration, detection, editor_compat, references, workflow

    app.include_router(editor_compat.router)
    app.include_router(batch_calibration.router)
    app.include_router(workflow.router)
    app.include_router(references.router)
    app.include_router(detection.router)


register_routers()
