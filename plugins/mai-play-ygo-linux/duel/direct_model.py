"""可取消的独立 Chat Completions 通道；异常不携带地址、密钥或响应正文。"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
from urllib.parse import urlsplit, urlunsplit


class DirectModelError(RuntimeError):
    """可以安全写入日志的接口错误。"""


@dataclass(frozen=True, repr=False)
class DirectModelSettings:
    base_url: str
    api_key: str = field(repr=False)
    model: str
    extra_body: str = "{}"

    def request_config(self):
        try:
            url = urlsplit(self.base_url.strip())
            valid = (url.scheme in {'http', 'https'} and url.hostname and url.port != 0
                     and url.username is None and url.password is None and not url.query and not url.fragment)
        except ValueError:
            valid = False
        if not valid:
            raise DirectModelError('独立模型 Base URL 无效：使用 http(s) 地址，不含账号、查询参数或片段')
        if not self.model.strip():
            raise DirectModelError('独立模型未填写模型名')
        if '\r' in self.api_key or '\n' in self.api_key:
            raise DirectModelError('独立模型 API Key 含无效换行')
        try:
            extra = json.loads(self.extra_body.strip() or '{}')
        except ValueError:
            raise DirectModelError('独立模型额外参数必须是 JSON 对象') from None
        if not isinstance(extra, dict):
            raise DirectModelError('独立模型额外参数必须是 JSON 对象')
        if {'model', 'messages', 'stream', 'max_tokens', 'temperature'} & extra.keys():
            raise DirectModelError('额外参数不能覆盖模型、消息、流式开关或输出额度与温度')
        path = url.path.rstrip('/')
        if not path.endswith('/chat/completions'):
            path += '/chat/completions'
        return urlunsplit((url.scheme, url.netloc, path, '', '')), extra


class DirectModelClient:
    def __init__(self, settings: DirectModelSettings):
        self.settings = settings
        self._url, self._extra = settings.request_config()
        # 仅启用独立通道时依赖 httpx；原有宿主任务模式仍可单独运行。
        try:
            import httpx
        except ImportError:
            raise DirectModelError('独立模型需要 httpx，请安装 requirements-direct-api.txt') from None
        self._httpx = httpx
        self._client = httpx.AsyncClient(follow_redirects=False)

    async def generate(self, prompt: str, *, max_tokens: int, timeout: float) -> dict:
        headers = {'Content-Type': 'application/json'}
        if self.settings.api_key.strip():
            headers['Authorization'] = 'Bearer ' + self.settings.api_key.strip()
        body = {**self._extra, 'model': self.settings.model.strip(),
                'messages': [{'role': 'user', 'content': prompt}],
                'temperature': 0.0, 'max_tokens': max_tokens, 'stream': False}
        try:
            # HTTPX 各阶段超时之外，再限制整个请求；取消会关闭正在等待的网络操作。
            response = await asyncio.wait_for(
                self._client.post(self._url, headers=headers, json=body, timeout=timeout),
                timeout=timeout,
            )
        except self._httpx.TimeoutException:
            raise asyncio.TimeoutError from None
        except self._httpx.RequestError:
            raise DirectModelError('独立模型网络请求失败') from None
        if response.status_code != 200:
            reason = {401: '鉴权失败', 402: '账号余额或额度不可用，请检查服务方账户或切换可用接口', 403: '访问被拒绝', 404: '地址或模型不存在',
                      429: '接口限流'}.get(response.status_code, '接口请求失败')
            raise DirectModelError(f'独立模型 HTTP {response.status_code}：{reason}')
        try:
            data = response.json()
            content = data['choices'][0]['message']['content']
            if not isinstance(content, str) or not content.strip():
                raise ValueError
        except (ValueError, KeyError, IndexError, TypeError):
            raise DirectModelError('独立模型未返回有效文本，请检查接口兼容性与思考设置') from None
        return {'success': True, 'response': content.strip()}

    async def close(self):
        await self._client.aclose()
