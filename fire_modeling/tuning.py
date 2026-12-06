"""Translate explicit field observations into supported FDS editor settings."""

import re
import unicodedata
import http.client
import json
import os


NUMBER = r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))"
WIND_DIRECTIONS = ("+x", "-x", "+y", "-y")
FIELDS = (
    ("temperature", "temperature_c", NUMBER + r"\s*(?:°\s*c|摄氏度|度c)", -30, 60, "环境温度", "℃"),
    (
        "humidity",
        "humidity_pct",
        r"(?:相对湿度|湿度|rh)\s*[:=是为]?\s*" + NUMBER + r"\s*%",
        0,
        100,
        "空气相对湿度",
        "%",
    ),
    (
        "rain_mm_h",
        None,
        NUMBER + r"\s*(?:mm\s*/\s*h|毫米\s*/\s*小时|毫米每小时)",
        0.1,
        50,
        "降雨强度",
        "mm/h",
    ),
    (
        "wind_speed",
        "wind_m_s",
        r"(?:风速|来流(?:速度)?|wind(?:\s+speed)?)\s*[:=为是约]?\s*"
        + NUMBER
        + r"\s*(?:m\s*/\s*s|米\s*/\s*秒|米每秒)",
        0,
        15,
        "来流速度",
        "m/s",
    ),
)


def suggest_conditions(keywords, facts, indoor, temperature):
    if not isinstance(keywords, str) or not 1 <= len(keywords.strip()) <= 500:
        raise ValueError("请输入 1 至 500 字工况描述")
    text = unicodedata.normalize("NFKC", keywords).lower().replace("−", "-")
    rows, notes = [], []

    def add(field, value, label, unit, source):
        rows.append(
            {
                "field": field,
                "value": value,
                "label": label,
                "unit": unit,
                "source": source,
                "stage": "FDS 重算",
            }
        )

    def resolve(mentioned, key, label):
        fact = facts.get(key, {})
        recorded = fact.get("value")
        if len(mentioned) > 1 or (mentioned and recorded is not None and recorded not in mentioned):
            notes.append(f"{label}存在多个取值，请核对现场记录后再填写。")
            return None, None
        if mentioned:
            return next(iter(mentioned)), "关键词中明确给出"
        if recorded is not None:
            return (
                recorded,
                f"冻结调参参照（{ {'measured': '实测', 'provided': '资料提供', 'estimated': '估计'}.get(fact.get('provenance'), '来源待核对') }）",
            )
        return None, None

    weather_tokens = {kind for kind in ("晴", "雨", "雪") if kind in text}
    if re.search(r"无雨|没下雨|不下雨|没有下雨", text):
        weather_tokens.discard("雨")
    weather, source = resolve(weather_tokens, "weather", "天气")
    if weather not in (None, "晴", "雨"):
        notes.append("当前 FDS 只支持晴天和液态降雨。")
        weather = None
    numeric = {}
    for field, fact, pattern, low, high, label, unit in FIELDS:
        values = {float(value) for value in re.findall(pattern, text)}
        if field == "wind_speed" and re.search(r"(?<!近)(?<!几乎)无风", text):
            values.add(0.0)
        value, provenance = resolve(values, fact, label)
        if value is not None and not low <= value <= high:
            notes.append(f"{label}超出当前 FDS 范围（{low}–{high} {unit}）。")
        elif value is not None:
            numeric[field] = (value, label, unit, provenance)

    rain = numeric.pop("rain_mm_h", None)
    if weather == "雨" and (
        rain is None or not 0 < numeric.get("temperature", (temperature,))[0] <= 60
    ):
        notes.append("液态降雨需要明确的降雨强度和高于 0 ℃ 的环境温度。")
    elif weather:
        add("weathers", [weather], "天气", "", source)
        if weather == "雨":
            add("rain_mm_h", *rain)
            notes.append("当前 Blender 不显示 FDS 雨滴轨迹。")
    elif rain:
        notes.append("降雨强度需与明确的雨天工况一起应用。")

    wind = numeric.pop("wind_speed", None)
    recorded_direction = str(facts.get("wind_direction", {}).get("value") or "")
    recorded_direction = unicodedata.normalize("NFKC", recorded_direction).lower().replace("−", "-")
    explicit_directions = {
        re.sub(r"\s", "", value) for value in re.findall(r"([+-]\s*[xy])(?![a-z0-9])", text)
    }
    known_directions = {
        re.sub(r"\s", "", value)
        for value in re.findall(r"([+-]\s*[xy])(?![a-z0-9])", recorded_direction)
    }
    direction_conflict = bool(
        known_directions and explicit_directions and known_directions != explicit_directions
    )
    directions = explicit_directions or known_directions
    if indoor and (wind or "风" in text):
        notes.append("室内请核对门窗及通风边界，统一风速不会进入室内 FDS 工况。")
    elif wind:
        if wind[0] == 0:
            add("wind_speed", *wind)
        elif direction_conflict or len(directions) != 1 or not directions.issubset(WIND_DIRECTIONS):
            notes.append("请核对机位及来流方向。当前可应用沿场景 ±X 或 ±Y 的明确来流。")
        else:
            add("wind_speed", *wind)
            add("wind_axis", directions.pop(), "来流方向", "", "场景坐标")
    elif "风" in text or "倾斜" in text or "偏转" in text:
        notes.append("请核对机位和来流，先建立无风基线，再用有记录的风速做单变量对照。")

    for field, item in numeric.items():
        add(field, *item)
    if not rows and not notes:
        notes.append("可提供带单位的温度、相对湿度、风速或降雨强度，以及场景坐标中的来流方向。")
    return {"mode": "rules", "suggestions": rows, "notes": notes}


def explain_locally(report):
    """Optionally explain validated settings with a locally installed Ollama model."""
    model = os.environ.get("AI07_TUNING_OLLAMA_MODEL", "").strip()
    if not model:
        return report
    host = os.environ.get("AI07_TUNING_OLLAMA_HOST", "127.0.0.1")
    connection = http.client.HTTPConnection(host, 11434, timeout=35)
    try:
        body = {
            "model": model,
            "stream": False,
            "options": {"num_predict": 100},
            "messages": [
                {
                    "role": "system",
                    "content": "用中文简述下列已校验建议的依据，以及下一次应如何验证。只解释提供的规则，避免新增参数、数值或推测实测值。",
                },
                {"role": "user", "content": json.dumps(report, ensure_ascii=False)},
            ],
        }
        connection.request(
            "POST", "/api/chat", json.dumps(body), {"Content-Type": "application/json"}
        )
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("本地模型未返回结果")
        explanation = json.loads(response.read(65537))["message"]["content"]
        if not isinstance(explanation, str) or not explanation.strip():
            raise ValueError("本地模型返回空解释")
        return {
            **report,
            "mode": "rules_with_local_model",
            "explanation": explanation.strip()[:800],
        }
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return {**report, "notes": [*report["notes"], "本地 AI 暂不可用，已生成规则建议。"]}
    finally:
        connection.close()
