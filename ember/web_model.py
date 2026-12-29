"""Optional, operator-configured text provider for the web workspace."""

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx2 as httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, SecretStr, StringConstraints, field_validator
from starlette.concurrency import run_in_threadpool

from .core import Actor, access, audit, digest
from .data import Input

router = APIRouter(prefix="/projects/{project}/web")
Current = Annotated[Actor, Depends(access)]
PROMPTS = {
    "chat": "清楚、简洁地回答问题。有不确定之处请说明。",
    "draft": "按用户要求起草文章，保留提供的事实，缺失信息标注待补。",
    "polish": "润色用户给出的文字，保留原意、数字和引用。默认只输出修订稿。",
    "outline": "提炼层次清楚的写作提纲，列出每段要点。",
    "summary": "据所给材料撰写简洁摘要，准确保留关键数据、结论和局限。",
}
TIMEOUT = 60
MAX_RESPONSE = 256 * 1024


class Provider(Input):
    endpoint: str = Field(max_length=512)
    model: str = Field(pattern=r"^[a-zA-Z0-9._:/-]{1,120}$")
    api_key: SecretStr

    @field_validator("endpoint")
    @classmethod
    def fixed_url(cls, value):
        # A local gateway may listen on plain HTTP. Remote requests always verify TLS.
        url = urlsplit(value)
        if (
            not re.fullmatch(r"https?://[A-Za-z0-9.-]+(?::[0-9]+)?/[-a-zA-Z0-9_./]+", value)
            or not url.hostname
            or url.port == 0
            or (url.scheme == "http" and url.hostname != "127.0.0.1")
        ):
            raise ValueError("模型地址无效")
        return value

    @field_validator("api_key")
    @classmethod
    def key(cls, value):
        if not re.fullmatch(r"[!-~]{1,4096}", value.get_secret_value()):
            raise ValueError("模型密钥无效")
        return value

    def public(self):
        url = urlsplit(self.endpoint)
        return {
            "origin": f"{url.scheme}://{url.netloc}",
            "model": self.model,
            "revision": digest(self.endpoint + "\n" + self.model),
        }


def load_provider():
    filename = os.environ.get("EMBER_WEB_MODEL_CONFIG")
    if not filename:
        return None
    try:
        return Provider.model_validate_json(Path(filename).read_bytes())
    except (OSError, ValueError):
        # Do not log configuration, validation errors or the credential.
        raise ValueError("请检查网页模型配置文件及读取权限") from None


Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]


class Turn(Input):
    question: Question
    answer: str = Field(min_length=1, max_length=16000)


class Chat(Input):
    mode: Literal["chat", "draft", "polish", "outline", "summary"]
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    confirmed: bool
    question: Question
    history: list[Turn] = Field(max_length=6)

    def messages(self):
        size = len(self.question) + sum(len(t.question) + len(t.answer) for t in self.history)
        if size > 24000:
            raise HTTPException(422, "对话超过 24000 字，请清空对话后再发送。")
        instruction = (
            "你是科研团队的文字助手。只能使用对话文字，无法访问项目文件或执行操作。"
            "不要编造数据、引文或已完成的操作。默认使用中文。"
        )
        messages = [{"role": "system", "content": instruction + PROMPTS[self.mode]}]
        for turn in self.history:
            messages.append({"role": "user", "content": turn.question})
            messages.append({"role": "assistant", "content": turn.answer})
        messages.append({"role": "user", "content": self.question})
        return messages


async def complete(provider, messages):
    payload = {"messages": messages, "model": provider.model, "max_tokens": 2048, "stream": False}
    headers = {
        "Authorization": "Bearer " + provider.api_key.get_secret_value(),
        "Accept-Encoding": "identity",
    }
    try:
        async with (
            asyncio.timeout(TIMEOUT),
            httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=TIMEOUT) as client,
            client.stream("POST", provider.endpoint, headers=headers, json=payload) as response,
        ):
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_raw():
                if len(raw) + len(chunk) > MAX_RESPONSE:
                    raise ValueError
                raw.extend(chunk)
        choice = json.loads(raw)["choices"][0]
        answer = choice["message"]["content"]
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 16000:
            raise ValueError
        answer.encode("utf-8")
        return {"answer": answer, "truncated": choice.get("finish_reason") == "length"}
    except (TimeoutError, httpx.TimeoutException):
        raise HTTPException(424, "模型响应超时，请稍后再试。") from None
    except (httpx.HTTPError, OSError, ValueError, LookupError, TypeError, RecursionError):
        raise HTTPException(424, "模型未能返回可用文本，请联系管理员检查端点。") from None


@router.get("/model")
def model(a: Current, request: Request):
    a.require("member")
    provider = request.app.state.web_model
    return {"provider": provider.public() if provider else None}


def record(a, action):
    with a.transaction():
        a.require("member")
        audit(a.db, a.id, a.project, action)


@router.post("/chat")
async def chat(a: Current, request: Request, body: Chat):
    a.require("member")
    provider = request.app.state.web_model
    if not provider:
        raise HTTPException(424, "服务器尚未配置网页模型。")
    if not body.confirmed or body.revision != provider.public()["revision"]:
        raise HTTPException(422, "请刷新并确认文字可以发送到当前模型。")
    messages = body.messages()
    # One outstanding call per member, at most two per service process. Never
    # hold a SQLite transaction while waiting for the provider.
    active = request.app.state.web_active
    if a.id in active or len(active) >= 2:
        raise HTTPException(429, "模型正在处理其他请求，请稍后再试。")
    active.add(a.id)
    try:
        await run_in_threadpool(record, a, "web.model.send")
        result = await complete(provider, messages)
        await run_in_threadpool(record, a, "web.model.reply")
        return result
    finally:
        active.remove(a.id)
