"""Kitool 固定中转入口：收敛凭证、目录查询和消费检查，不保存用户数据。"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from typing import Literal

import requests
from dify_plugin.errors.model import (
    CredentialsValidateFailedError,
    InvokeAuthorizationError,
    InvokeBadRequestError,
    InvokeConnectionError,
    InvokeError,
    InvokeRateLimitError,
    InvokeServerUnavailableError,
)

BASE_URL = "https://kitool.ai/v1"


def api_key(credentials: Mapping) -> str:
    """只接受非空、可安全放入请求头的密钥；错误不回显输入。"""
    value = credentials.get("api_key")
    key = value.strip() if isinstance(value, str) else ""
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise InvokeAuthorizationError("Enter a valid Kitool API key.")
    return key


@contextmanager
def request(
    key: str,
    path: Literal["models", "usage", "chat/completions"],
    *,
    payload: dict | None = None,
) -> Iterator[requests.Response]:
    """只向固定域名发起一次请求。关闭跳转和付费重试，确保流中断后也释放连接。"""
    try:
        with requests.request(
            "POST" if payload is not None else "GET",
            f"{BASE_URL}/{path}",
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
            stream=bool(payload and payload["stream"]),
            allow_redirects=False,
            timeout=(5, 240 if payload is not None else 15),
        ) as response:
            # 网关错误正文可能含用户数据或上游诊断，不能原样交给 Dify。
            status = response.status_code
            if status in (401, 403):
                raise InvokeAuthorizationError(
                    "Check the Kitool key, group access and quota."
                )
            if status in (402, 429):
                raise InvokeRateLimitError(
                    "Kitool balance, quota or rate limit reached."
                )
            if status >= 500:
                raise InvokeServerUnavailableError("Kitool is temporarily unavailable.")
            if status != 200:
                raise InvokeBadRequestError(f"Kitool rejected {path} (HTTP {status}).")
            response.encoding = "utf-8"
            yield response
    except requests.RequestException:
        raise InvokeConnectionError("Could not complete the Kitool request.") from None


def metadata(key: str, path: Literal["models", "usage"]) -> dict:
    """读取非生成接口的 JSON；拒绝 HTML 页面、错误信封和畸形数据。"""
    with request(key, path) as response:
        try:
            data = response.json()
        except ValueError:
            raise InvokeServerUnavailableError(
                "Kitool returned invalid metadata."
            ) from None
    if not isinstance(data, dict) or data.get("error"):
        raise InvokeServerUnavailableError("Kitool metadata is unavailable.")
    return data


def chat_models(key: str) -> dict[str, dict]:
    """按本次密钥获取目录。保留别名和未声明类型的旧模型，排除明确非文本输出。"""
    rows = metadata(key, "models").get("data")
    if not isinstance(rows, list):
        raise InvokeServerUnavailableError("Invalid Kitool model catalog.")
    models = {}
    for item in rows:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("id"), str)
            or not item["id"]
        ):
            continue
        if item.get("modelType") in (
            "embedding",
            "text-embedding",
            "rerank",
            "image",
            "video",
            "tts",
        ):
            continue
        outputs = item.get("outputModalities")
        if isinstance(outputs, list) and outputs and "text" not in outputs:
            continue
        models[item["id"]] = item
    if not models:
        raise InvokeAuthorizationError("This Kitool key has no available chat models.")
    return models


def daily_budget(credentials: Mapping) -> Decimal | None:
    """留空表示不做每日消费预检；显式配置无效时不允许悄悄关闭保护。"""
    value = credentials.get("daily_budget_usd")
    if value is None or not str(value).strip():
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        amount = Decimal("NaN")
    if not amount.is_finite() or amount <= 0:
        raise InvokeBadRequestError(
            "Daily spend threshold must be a positive USD amount."
        )
    return amount


def check_usage(key: str, budget: Decimal | None) -> None:
    """检查密钥状态及已入账消费；只使用密钥级口径，不把首个路由组的余额当作全局余额。"""
    report = metadata(key, "usage")
    if report.get("status") == "quota_exhausted":
        raise InvokeRateLimitError("Kitool API key quota exhausted.")
    if report.get("isValid") is not True or report.get("status", "active") != "active":
        raise InvokeAuthorizationError(
            "The Kitool key is invalid, disabled or expired."
        )
    # 部分密钥状态仍为 active，但总额度或窗口额度已耗尽；无限订阅的 -1 不是欠费。
    if report.get("mode") == "quota_limited":
        if report.get("remaining") == 0:
            raise InvokeRateLimitError("Kitool API key quota exhausted.")
        windows = report.get("rate_limits")
        if isinstance(windows, list) and any(
            isinstance(limit, dict) and limit.get("remaining") == 0 for limit in windows
        ):
            raise InvokeRateLimitError("Kitool API key spending window exhausted.")
    if budget is None:
        return
    # 同一密钥跨分组、跨应用共用今日花费。用网关的日界线，不用 Dify 主机时间。
    try:
        spent = Decimal(str(report["usage"]["today"]["actual_cost"]))
    except (KeyError, TypeError, InvalidOperation):
        spent = Decimal("NaN")
    if not spent.is_finite() or spent < 0:
        raise InvokeServerUnavailableError(
            "Cannot verify Kitool daily spend; request paused."
        )
    if spent >= budget:
        raise InvokeRateLimitError("Daily spend threshold reached for this Kitool key.")


def validate(credentials: Mapping, model: str | None = None) -> None:
    """保存时只读检查权限和用量，避免用计费对话测试用户凭证。"""
    try:
        key = api_key(credentials)
        check_usage(key, daily_budget(credentials))
        models = chat_models(key)
        if model is not None and model not in models:
            raise InvokeBadRequestError(
                "Choose a chat model ID listed for this Kitool key."
            )
    except InvokeError as exc:
        raise CredentialsValidateFailedError(str(exc)) from None
