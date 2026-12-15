"""
快脑 (System 1 · FastBrain)：
- 挂载世界状态黑板 (Zero-Tool-RTT) 与四层跨天记忆混合召回；
- 云边「认知范式」三级弹性切换：
  * L1 (4G/5G 满血): DeepSeek-V3 (含 Function Calling) + 云端高精视觉 VLM (未配云端 Key 时无缝使用本机 Ollama Qwen3.5 原生多模态)
  * L2 (1格极弱网): 裁剪多跳工具循环、暂停图片上云，百字节流式保智商 (看图自动走本机 Qwen3.5 原生多模态)
  * L3 (无人区纯离线): 确定性本地 SQLite 路书/记忆事实预检索 + 本地 Ollama (qwen3.5:9b / 4b, 关闭思考链 <100ms 首包) 专职拟人化口语表达 (Verbalizer)
  * 终极零依赖兜底: 若未配云端 Key 且未装 Ollama，自动由离线记忆+路书融合引擎流畅应答，100% 零报错！
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
from openai import AsyncOpenAI

from ..blackboard import WorldStateBlackboard
from ..config import Settings
from ..memory import MemoryRecallEngine
from ..roadbook import RoadbookRepository
from .cockpit_tools import COCKPIT_TOOLS_SCHEMA
from .llm_router import LLMRouterManager, _needs_system_proxy, _should_disable_reasoning
from .persona import (
    SENTENCE_SPLIT_RE,
    build_system_prompt,
    clean_for_speech,
    extract_emotion_and_clean,
)

# 首句短分句切分器：首句满 8 字遇到逗号/顿号立即切出送 TTS，把首音开口延迟压缩 50%+
FIRST_CLAUSE_SPLIT_RE = re.compile(r"(?<=[，、。！？!?；;~\n])")

# 智能工具按需挂载：仅在用户话语包含操控/实时查询/记偏好意图词时注入 9 个 JSON 工具 Schema，纯风景闲聊首包直省 ~900ms！
TOOL_INTENT_TRIGGER_RE = re.compile(
    r"(换|切|变|改|调|选形象|声音|音色|声线|口音|陕西|男声|女声|moss|550|人物|模型|形象|角色|钟离|公子|星野|仙狐|柴犬|小春|名取|阿凯|星瞳|"
    r"性格|人设|毒舌|损友|治愈|沉稳|动作|挥手|卖萌|比耶|比心|星星眼|"
    r"自检|检查|体检|就绪|接口|配置|模块|"
    r"天气|气温|几度|多少度|冷不冷|热不热|起雾|下雨|下雪|在哪|位置|什么路|哪条街|实况|"
    r"加油|油站|92|95|充电|医院|卫生院|吸氧|酒店|宾馆|住宿|吃饭|餐馆|面馆|火锅|修车|服务区|附近|周边|哪有|哪里有|多远|"
    r"记住|记下|别忘|外号|起名|取名|不喝|不吃|习惯|偏好|"
    r"安静|闭嘴|别说话|静音|勿扰|专心开|恢复聊天)",
    re.IGNORECASE,
)


class FastBrain:
    def __init__(
        self,
        cfg: Settings,
        roadbook: RoadbookRepository,
        recall_engine: MemoryRecallEngine,
        on_quiet_mode: Callable[[int], None] | None = None,
        on_cockpit_tool: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
        llm_router: LLMRouterManager | None = None,
    ) -> None:
        self.cfg = cfg
        self.roadbook = roadbook
        self.recall_engine = recall_engine
        self.on_quiet_mode = on_quiet_mode
        self.on_cockpit_tool = on_cockpit_tool
        self.llm_router = llm_router or LLMRouterManager(cfg)

        self.network_tier: str = "L1"
        self.last_rtt_ms: int = 65
        self._probe_task: asyncio.Task[None] | None = None
        self._running = False
        self._resolved_local_model: str | None = None
        self.installed_local_models: list[str] = []
        self.ollama_ready: bool = False
        self._local_http: httpx.AsyncClient | None = None
        self._cloud_http_direct: httpx.AsyncClient | None = None
        self._cloud_http_proxy: httpx.AsyncClient | None = None
        self._no_reasoning_param_models: set[str] = set()

    @property
    def cloud_llm_configured(self) -> bool:
        return self.llm_router.resolve_cloud_endpoint("chat", "L1") is not None

    @property
    def cloud_vlm_configured(self) -> bool:
        return self.llm_router.resolve_cloud_endpoint("vision", "L1") is not None

    async def ensure_local_ollama(self) -> str:
        """探测本地离线推理服务与已装多模态模型列表；若未启动则尝试无头拉起。"""
        base_v1 = self.llm_router.offline_base_url or self.cfg.ollama_base_url
        preferred = self.llm_router.offline_preferred_model or self.cfg.ollama_text_model
        tags_url = base_v1.rstrip("/").removesuffix("/v1") + "/api/tags"
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(trust_env=False, timeout=2.0) as hc:
                    r = await hc.get(tags_url)
                    names = [m["name"] for m in r.json().get("models", []) if m.get("name")]
                    self.installed_local_models = names
                    self.ollama_ready = bool(names)
                    if preferred in names:
                        self._resolved_local_model = preferred
                        return self._resolved_local_model
                    for cand in ("qwen3.5:9b", "qwen3.5:4b", "qwen3.5:2b", "qwen3.8:latest", "qwen3.6:27b"):
                        if cand in names:
                            self._resolved_local_model = cand
                            return cand
                    if names:
                        self._resolved_local_model = names[0]
                        return names[0]
            except Exception:
                if attempt == 0 and shutil.which("ollama") and ("127.0.0.1" in base_v1 or "localhost" in base_v1):
                    env = os.environ.copy()
                    if "OLLAMA_MODELS" not in env and os.path.isdir(r"D:\ProgramData\ollama\manifests"):
                        env["OLLAMA_MODELS"] = r"D:\ProgramData\ollama"
                    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    try:
                        subprocess.Popen(
                            ["ollama", "serve"],
                            env=env,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            creationflags=creationflags,
                        )
                        await asyncio.sleep(2.2)
                    except Exception:
                        break
        return self._resolved_local_model or preferred

    async def _warmup_cloud_connection(self) -> None:
        """启动时后台预热云端大模型 TLS Keep-Alive 连接池，消除首轮对话 ~1.2s 的冷握手开销。"""
        ep = self.llm_router.resolve_cloud_endpoint("chat", "L1")
        if ep is None or ep.is_local:
            return
        try:
            hc = self._get_http_client(ep.base_url, timeout_sec=8.0)
            await hc.get(ep.base_url.rstrip("/") + "/models", headers={"Authorization": f"Bearer {ep.api_key}"})
        except Exception:
            pass

    def _get_http_client(self, base_url: str, timeout_sec: float) -> httpx.AsyncClient:
        is_local = ("127.0.0.1" in base_url) or ("localhost" in base_url)
        pool_limits = httpx.Limits(max_connections=12, max_keepalive_connections=6, keepalive_expiry=90.0)
        if is_local:
            if self._local_http is None or self._local_http.is_closed:
                self._local_http = httpx.AsyncClient(trust_env=False, timeout=timeout_sec * 3, limits=pool_limits)
            return self._local_http
        if _needs_system_proxy(base_url):
            if self._cloud_http_proxy is None or self._cloud_http_proxy.is_closed:
                self._cloud_http_proxy = httpx.AsyncClient(trust_env=True, timeout=timeout_sec * 3, limits=pool_limits)
            return self._cloud_http_proxy
        if self._cloud_http_direct is None or self._cloud_http_direct.is_closed:
            self._cloud_http_direct = httpx.AsyncClient(trust_env=False, timeout=timeout_sec * 3, limits=pool_limits)
        return self._cloud_http_direct

    async def start_network_probe(self, get_sim_hint: Callable[[], str | None]) -> None:
        await self.ensure_local_ollama()
        asyncio.create_task(self._warmup_cloud_connection())
        self._running = True
        self._probe_task = asyncio.create_task(self._probe_loop(get_sim_hint))

    async def stop(self) -> None:
        self._running = False
        if self._probe_task:
            self._probe_task.cancel()
        for client_attr in ("_local_http", "_cloud_http_direct", "_cloud_http_proxy"):
            c = getattr(self, client_attr, None)
            if c is not None:
                await c.aclose()
                setattr(self, client_attr, None)

    async def _probe_loop(self, get_sim_hint: Callable[[], str | None]) -> None:
        while self._running:
            hint = get_sim_hint()
            if hint in ("L1", "L2", "L3"):
                self.network_tier = hint
                self.last_rtt_ms = {"L1": 65, "L2": 1150, "L3": 9999}[hint]
                await asyncio.sleep(2.0)
                continue

            if not self.llm_router.has_any_cloud_task_configured():
                # 纯本地模式直接锁定零等待本地引擎，不浪费外网探测超时
                self.network_tier = "L1" if self.ollama_ready else "L3"
                self.last_rtt_ms = 12 if self.ollama_ready else 9999
                await asyncio.sleep(4.0)
                continue

            t0 = time.monotonic()
            try:
                hc = self._get_http_client("https://www.volcengine.com", timeout_sec=2.2)
                await hc.head("https://www.volcengine.com", timeout=2.2)
                rtt_ms = int((time.monotonic() - t0) * 1000)
                self.last_rtt_ms = rtt_ms
                self.network_tier = "L1" if rtt_ms < 800 else "L2"
            except Exception:
                self.last_rtt_ms = 9999
                self.network_tier = "L3"
            await asyncio.sleep(3.0)

    def _build_deterministic_facts(self, user_text: str, blackboard: WorldStateBlackboard) -> str:
        """L2/L3 确定性代码预检索：把安全知识、前方补给查准喂给模型，消灭小模型工具调用幻觉。"""
        facts: list[str] = []
        if any(k in user_text for k in ("高反", "头疼", "头晕", "头胀", "暗冰", "打滑", "雪地", "下坡", "刹车", "防滑链", "胎压")):
            kb = self.roadbook.search_safety_kb(user_text)
            for item in kb[:2]:
                facts.append(f"- {item['topic']}：{item['content']}")

        if any(k in user_text for k in ("油", "加油", "医院", "吸氧", "供氧", "酒店", "住", "垭口", "镇")):
            places = self.roadbook.search_ahead_places(blackboard.lat, blackboard.lng, category="all", max_km=140.0)
            if places:
                p_str = "；".join(f"{p['name']}({p['dist_km']}km,海拔{p.get('altitude_m',0)}m)" for p in places[:4])
                facts.append(f"- 前方140km内节点与补给：{p_str}")
        return "\n".join(facts)

    async def stream_reply(
        self,
        user_text: str,
        blackboard: WorldStateBlackboard,
        working_context: list[dict[str, str]],
        memory_bundle: dict[str, Any],
        media_snapshots: list[dict[str, Any]] | None = None,
        on_emotion: Callable[[str, str], Awaitable[None]] | None = None,
        moss_mode: bool = False,
        male_buddy_mode: bool = False,
        personality: str = "lively_cute",
        character_name: str = "",
        prompt_state_getter: Callable[[], dict[str, Any]] | None = None,
    ) -> AsyncIterator[tuple[str, str]]:
        """
        流式产出 `(单句语音文本, brain_provider)`。
        支持云端 DeepSeek-V3 与本地 Ollama Qwen3.5 原生 Function Calling 调用座舱工具，并在调用切换后即时刷新人设！
        """
        det_facts = self._build_deterministic_facts(user_text, blackboard)
        primary_image_url = media_snapshots[0]["data_url"] if media_snapshots else None
        active_task = "vision" if primary_image_url else "chat"
        cloud_ep = self.llm_router.resolve_cloud_endpoint(active_task, network_tier=self.network_tier)
        use_rich_cloud_ctx = (cloud_ep is not None) and (not cloud_ep.is_local) and (self.network_tier == "L1")

        def _build_current_sys_prompt(rich_flag: bool = use_rich_cloud_ctx) -> str:
            if prompt_state_getter:
                st = prompt_state_getter()
                return build_system_prompt(
                    blackboard=blackboard,
                    memory_block=memory_bundle.get("memory_prompt", ""),
                    extra_facts=det_facts,
                    moss_mode=bool(st.get("moss_mode", moss_mode)),
                    male_buddy_mode=bool(st.get("male_buddy_mode", male_buddy_mode)),
                    personality=str(st.get("personality", personality)),
                    character_name=str(st.get("character_name", character_name)),
                    rich_context=rich_flag,
                )
            return build_system_prompt(
                blackboard=blackboard,
                memory_block=memory_bundle.get("memory_prompt", ""),
                extra_facts=det_facts,
                moss_mode=moss_mode,
                male_buddy_mode=male_buddy_mode,
                personality=personality,
                character_name=character_name,
                rich_context=rich_flag,
            )

        sys_prompt = _build_current_sys_prompt(use_rich_cloud_ctx)
        provider_used = ""

        # 1. 按任务类型 (vision 看图 vs chat 对话/工具) 动态匹配配置的云端兼容模型
        #    L1 高速云端模型自动开放 24 条深度对话上下文 + 完整路书人文档案，按需挂载工具省去 ~900ms 冗余解析！
        need_turn_tools = (primary_image_url is None) and bool(TOOL_INTENT_TRIGGER_RE.search(user_text))
        if cloud_ep is not None:
            tag = f"{active_task}_{cloud_ep.model}_{self.network_tier.lower()}"
            cloud_ctx_window = working_context[-6:] if self.network_tier == "L2" else working_context[-24:]
            try:
                async for sent in self._stream_openai_compatible(
                    base_url=cloud_ep.base_url,
                    api_key=cloud_ep.api_key,
                    model=cloud_ep.model,
                    sys_prompt=sys_prompt,
                    working_context=cloud_ctx_window,
                    user_text=user_text,
                    blackboard=blackboard,
                    image_data_url=primary_image_url if active_task == "vision" else None,
                    provider_tag=tag,
                    on_emotion=on_emotion,
                    enable_tools=(cloud_ep.enable_tools and need_turn_tools),
                    first_token_timeout=cloud_ep.timeout_sec,
                    sys_prompt_rebuilder=lambda: _build_current_sys_prompt(use_rich_cloud_ctx),
                ):
                    provider_used = tag
                    yield (sent, provider_used)
            except Exception:
                # 单次请求超时仅当前轮无感回退本地保底，不盲目锁死全局 L3，交由后台探针客观判定真断网
                provider_used = ""

        # 2. 本机 / 车载零刻 Ollama 原生统一多模态兜底 (采用紧凑 10 条上下文保持 <350ms 离线极速首包)
        if not provider_used:
            try:
                local_sys_prompt = _build_current_sys_prompt(False)
                local_model = self._resolved_local_model or await self.ensure_local_ollama()
                local_ep = self.llm_router.resolve_local_endpoint(active_task, resolved_local_model=local_model)
                tag = f"local_ollama_{local_ep.model}"
                async for sent in self._stream_openai_compatible(
                    base_url=local_ep.base_url,
                    api_key=local_ep.api_key,
                    model=local_ep.model,
                    sys_prompt=local_sys_prompt,
                    working_context=working_context[-10:],
                    user_text=user_text,
                    blackboard=blackboard,
                    image_data_url=primary_image_url,
                    provider_tag=tag,
                    on_emotion=on_emotion,
                    enable_tools=need_turn_tools,
                    first_token_timeout=local_ep.timeout_sec,
                    sys_prompt_rebuilder=lambda: _build_current_sys_prompt(False),
                ):
                    provider_used = tag
                    yield (sent, provider_used)
            except Exception:
                provider_used = ""

        # 3. 终极零外部依赖路书+跨天记忆融合应答器 (永不报错保底)
        if not provider_used:
            emo, fallback_sents = self._build_resilient_companion_fallback(
                user_text=user_text,
                blackboard=blackboard,
                memory_bundle=memory_bundle,
                media_snapshots=media_snapshots,
                det_facts=det_facts,
                moss_mode=moss_mode,
            )
            tag = "offline_companion_fallback"
            if on_emotion:
                await on_emotion(emo, tag)
            for s in fallback_sents:
                yield (s, tag)

    async def _stream_openai_compatible(
        self,
        base_url: str,
        api_key: str,
        model: str,
        sys_prompt: str,
        working_context: list[dict[str, str]],
        user_text: str,
        blackboard: WorldStateBlackboard,
        image_data_url: str | None,
        provider_tag: str,
        on_emotion: Callable[[str, str], Awaitable[None]] | None,
        enable_tools: bool = False,
        first_token_timeout: float | None = None,
        sys_prompt_rebuilder: Callable[[], str] | None = None,
    ) -> AsyncIterator[str]:
        timeout_sec = first_token_timeout or self.llm_router.first_token_timeout_sec
        http_client = self._get_http_client(base_url, timeout_sec)

        if True:
            client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=timeout_sec * 3,
                max_retries=0,
                http_client=http_client,
            )

            messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
            messages.extend(working_context)

            if image_data_url:
                messages.append(
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": image_data_url}},
                            {"type": "text", "text": user_text},
                        ],
                    }
                )
            else:
                messages.append({"role": "user", "content": user_text})

            create_kwargs: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": True,
                "temperature": 0.25 if (enable_tools and not image_data_url) else 0.72,
            }
            if _should_disable_reasoning(model) and model not in self._no_reasoning_param_models:
                create_kwargs["reasoning_effort"] = "none"
            if enable_tools and not image_data_url:
                create_kwargs["tools"] = COCKPIT_TOOLS_SCHEMA

            try:
                stream = await asyncio.wait_for(client.chat.completions.create(**create_kwargs), timeout=timeout_sec)
            except Exception as create_err:
                if "reasoning_effort" in create_kwargs and "400" in str(create_err):
                    self._no_reasoning_param_models.add(model)
                    create_kwargs.pop("reasoning_effort", None)
                    stream = await asyncio.wait_for(
                        client.chat.completions.create(**create_kwargs), timeout=timeout_sec
                    )
                else:
                    raise

            buf = ""
            emotion_dispatched = False
            first_clause_yielded = False
            tool_calls_acc: dict[int, dict[str, str]] = {}
            it = stream.__aiter__()
            first_chunk_checked = False

            while True:
                try:
                    if not first_chunk_checked:
                        chunk = await asyncio.wait_for(it.__anext__(), timeout=timeout_sec)
                        first_chunk_checked = True
                    else:
                        chunk = await asyncio.wait_for(it.__anext__(), timeout=6.0)
                except StopAsyncIteration:
                    break

                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta

                if getattr(delta, "tool_calls", None):
                    for tc in delta.tool_calls:
                        tc_id = getattr(tc, "id", None) or ""
                        key = tc.index if tc.index is not None else 0
                        if tc_id and key in tool_calls_acc and tool_calls_acc[key]["id"] and tool_calls_acc[key]["id"] != tc_id:
                            key = max(tool_calls_acc.keys()) + 1
                        entry = tool_calls_acc.setdefault(key, {"id": tc_id, "name": "", "args": ""})
                        if tc_id and not entry["id"]:
                            entry["id"] = tc_id
                        if tc.function and tc.function.name:
                            entry["name"] += tc.function.name
                        if tc.function and tc.function.arguments:
                            entry["args"] += tc.function.arguments
                    continue

                token = delta.content or ""
                if not token:
                    continue
                buf += token

                if not emotion_dispatched and ("]" in buf or len(buf) > 16):
                    emo, buf = extract_emotion_and_clean(buf)
                    emotion_dispatched = True
                    if on_emotion:
                        await on_emotion(emo, provider_tag)

                if emotion_dispatched:
                    splitter = (
                        FIRST_CLAUSE_SPLIT_RE
                        if (not first_clause_yielded and len(buf) >= 8)
                        else SENTENCE_SPLIT_RE
                    )
                    parts = splitter.split(buf)
                    if len(parts) > 1:
                        for p in parts[:-1]:
                            clean_s = clean_for_speech(p)
                            if clean_s:
                                first_clause_yielded = True
                                yield clean_s
                        buf = parts[-1]

            if tool_calls_acc:
                tool_results = []
                for tc in tool_calls_acc.values():
                    res = await self._execute_l1_tool(tc["name"], tc["args"], blackboard)
                    tool_results.append(f"[{tc['name']}执行完成]: {json.dumps(res, ensure_ascii=False)}")
                # 工具执行可能已切换人物形象、音色或性格，立即重建最新人设 System Prompt 让新角色当场接话！
                refreshed_sys_prompt = sys_prompt_rebuilder() if sys_prompt_rebuilder else sys_prompt
                followup = (
                    f"车主刚才说：{user_text}\n"
                    f"你已成功执行座舱工具：\n"
                    + "\n".join(tool_results)
                    + "\n请直接以当前生效的最新角色身份与性格口吻，用1~2句自然鲜活的口语回应车主（不要暴露JSON或函数名）："
                )
                async for s in self._stream_openai_compatible(
                    base_url=base_url,
                    api_key=api_key,
                    model=model,
                    sys_prompt=refreshed_sys_prompt,
                    working_context=working_context,
                    user_text=followup,
                    blackboard=blackboard,
                    image_data_url=None,
                    provider_tag=provider_tag,
                    on_emotion=on_emotion,
                    enable_tools=False,
                    first_token_timeout=timeout_sec,
                ):
                    yield s
                return

            if buf.strip():
                if not emotion_dispatched:
                    emo, buf = extract_emotion_and_clean(buf)
                    if on_emotion:
                        await on_emotion(emo, provider_tag)
                clean_tail = clean_for_speech(buf)
                if clean_tail:
                    yield clean_tail

    async def _execute_l1_tool(self, name: str, raw_args: str, blackboard: WorldStateBlackboard) -> Any:
        try:
            args = json.loads(raw_args) if raw_args else {}
        except Exception:
            args = {}

        if name == "search_ahead_places":
            cat = str(args.get("category", "all"))
            max_km = float(args.get("max_km", 80))
            offline_items = self.roadbook.search_ahead_places(
                blackboard.lat,
                blackboard.lng,
                category=cat,
                max_km=max_km,
            )
            kw_map = {"gas_92": "加油站", "hospital": "医院", "oxygen_hotel": "酒店"}
            kw = str(args.get("keyword") or kw_map.get(cat, "")).strip()
            amap_pois: list[dict[str, Any]] = []
            if kw and self.network_tier in ("L1", "L2") and self.cfg.amap_web_key:
                try:
                    amap_res = await self.roadbook.query_amap_weather_or_poi(
                        "poi", kw, blackboard.lat, blackboard.lng, radius_m=int(min(50, max_km) * 1000)
                    )
                    amap_pois = amap_res.get("pois") or []
                except Exception:
                    amap_pois = []
            return {"amap_nearby_pois": amap_pois, "g318_roadbook_ahead": offline_items[:5]}

        if name == "query_live_weather_and_location":
            target_city = str(args.get("target_city") or "").strip()
            action = "weather" if (target_city and target_city not in ("当前", "这里", "本地", "附近")) else "regeo"
            try:
                res = await self.roadbook.query_amap_weather_or_poi(
                    action, target_city, blackboard.lat, blackboard.lng
                )
                return {
                    "current_street_address": res.get("formatted_address") or "",
                    "live_weather": res.get("weather_live"),
                    "source": res.get("source"),
                }
            except Exception as exc:
                return {"source": "offline_fallback", "error": str(exc)}
        if name == "remember_companion_fact":
            self.recall_engine.upsert_companion_memory(
                category=str(args.get("category", "user_preference")),
                mem_key=str(args.get("mem_key", f"fact_{int(time.time())}")),
                content=str(args.get("content", "")),
                origin_day=blackboard.trip_day,
            )
            return {"remembered": True}
        if name == "toggle_quiet_mode":
            mins = int(args.get("duration_minutes", 30))
            if self.on_quiet_mode:
                self.on_quiet_mode(mins)
            return {"quiet_minutes": mins}
        if self.on_cockpit_tool:
            return await self.on_cockpit_tool(name, args)
        return {"ok": True}

    def _build_resilient_companion_fallback(
        self,
        user_text: str,
        blackboard: WorldStateBlackboard,
        memory_bundle: dict[str, Any],
        media_snapshots: list[dict[str, Any]] | None,
        det_facts: str,
        moss_mode: bool = False,
    ) -> tuple[str, list[str]]:
        """零依赖旅伴兜底核：即便断网且未开 Ollama，也能融合跨天记忆、专属梗与当前海拔鲜活对答。"""
        nearest = blackboard.nearest_milestone or {}
        ahead = blackboard.ahead_milestones[0] if blackboard.ahead_milestones else nearest
        alt = int(blackboard.altitude_m)
        jokes = memory_bundle.get("inside_jokes") or []
        joke_tail = f"咱们的{jokes[0]['content'][:22]}今天状态依旧拉满！" if jokes else ""

        if moss_mode:
            risk = ahead.get("winter_ice_risk", "low")
            emo = "warn" if risk in ("high", "extreme") else "calm"
            tip = ahead.get("driving_tips", "路面附着力正常，请保持巡航车距。")
            return (
                emo,
                [
                    f"MOSS提示您：当前位于{blackboard.current_section}，实时海拔{alt}米。",
                    f"前方{ahead.get('direct_dist_km', 5)}公里抵达{ahead.get('name', '下一节点')}；道路千万条，安全第一条，{tip}",
                ],
            )

        if media_snapshots:
            slots_str = "、".join(m["camera_slot"] for m in media_snapshots)
            return (
                "excited",
                [
                    f"帮你把{slots_str}视角的画面连同海拔{alt}米坐标一块钉进Day{blackboard.trip_day}手账胶囊啦！",
                    f"咱们正开在{blackboard.current_section}，前面{ahead.get('direct_dist_km', 3)}公里就是{ahead.get('name', '观景台')}。",
                ],
            )

        recalled = memory_bundle.get("recalled_capsules") or []
        if recalled and any(k in user_text for k in ("昨天", "前天", "之前", "记得", "回忆")):
            rc = recalled[0]
            return (
                "happy",
                [
                    f"当然记得！Day{rc['trip_day']}咱们在{rc['nearest_milestone']}海拔{rc['altitude_m']}米那会儿，你可是记过「{rc['user_raw_text'][:32]}」呢。",
                    f"一转眼今天都Day{blackboard.trip_day}开到{blackboard.current_section}啦！{joke_tail}".strip(),
                ],
            )

        if det_facts:
            first_fact = det_facts.splitlines()[0].lstrip("- ")
            return (
                "care",
                [
                    f"咱现在海拔{alt}米，{first_fact[:68]}",
                    f"前面{ahead.get('direct_dist_km', 5)}公里到{ahead.get('name', '下一节点')}，稳住节奏咱不急！",
                ],
            )

        risk = ahead.get("winter_ice_risk", "low")
        emo = "warn" if risk in ("high", "extreme") else "happy"
        return (
            emo,
            [
                f"Day{blackboard.trip_day}咱们正巡航在{blackboard.current_section}，实时海拔{alt}米！",
                f"前方{ahead.get('direct_dist_km', 5)}公里就是{ahead.get('name', '前方路段')}，{ahead.get('driving_tips', '视野开阔，随时跟我唠两句~')}",
            ],
        )
