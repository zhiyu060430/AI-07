"""Single source for job result payloads: timing survives every terminal state."""

import re
import time
import httpx
from fire_modeling.io import read_json


class JobFailure(RuntimeError):
    """A failure whose message is safe and useful to show to an operator."""


def elapsed_s(start):
    return round(time.time() - start, 2)


def success_result(job, start, job_root):
    result = {
        "elapsed_s": elapsed_s(start),
        "route": job["payload"].get("route"),
        "paid_llm_tokens": 0,
    }
    artifact = {"fid": "evaluation.json", "detector-pair": "comparison.json"}.get(job["kind"])
    if artifact:
        result = {**read_json(job_root / artifact), **result}
    if job["kind"] == "fid":
        result["evaluation_snapshot"] = job["payload"].get("evaluation_snapshot", {})
    if job["kind"] == "simulation":
        result["simulation_url"] = f"/api/simulations/{job['id']}"
    return result


def failure_result(exc, start):
    return {"error": failure_message(exc), "elapsed_s": elapsed_s(start)}


def failure_message(exc):
    if isinstance(exc, JobFailure):
        return str(exc)
    if isinstance(exc, httpx.HTTPError):
        return "工作进程与平台通信失败，任务未完成；请确认平台服务正常后重试"
    if isinstance(exc, FileNotFoundError):
        return "缺少运行所需的文件或可执行程序，请查看详细日志"
    if isinstance(exc, PermissionError):
        return "没有访问运行文件或端口的权限，请查看详细日志"
    if isinstance(exc, (RuntimeError, ValueError)) and re.search(r"[\u4e00-\u9fff]", str(exc)):
        return str(exc)
    return "任务执行失败，请查看详细日志"
