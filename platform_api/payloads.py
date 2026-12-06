"""Explicit request requirements shared by HTTP boundaries."""


def require(data, *fields):
    """Raise a 400-mapped error when a caller omits a required field."""
    missing = [field for field in fields if data.get(field) is None]
    if missing:
        raise ValueError("请求缺少必需字段：" + "、".join(missing))
