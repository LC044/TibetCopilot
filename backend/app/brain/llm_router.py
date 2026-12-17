"""
通用多任务大模型路由器 (Task-Based Generic OpenAI-Compatible LLM Router)：
- 彻底解耦单一厂商绑定，原生支持任意 OpenAI 兼容接口（阿里百炼千问、火山方舟豆包、硅基流动、智谱GLM、DeepSeek、Gemini兼容、OpenRouter、本机/局域网 Ollama 等）；
- 支持按「不同任务」独立分配不同价位/规格的模型以极致节约成本：
  1. `chat` (高频实时对话 & 座舱工具调用)：可配高性价比极速模型或全模态统一模型，也可设纯本地免费模式；
  2. `vision` (低频按需车窗看图认雪山)：支持「直接复用对话主模型(一把Key通吃)」、「单独指定高精视觉模型」或「走本地免费多模态」；
  3. `background` (异步慢脑记忆提炼 & 编年史润色)：默认走本地免费模型 0 账单，也可指定免费/超低价 Flash/Lite 模型；
  4. `offline` (L3 川藏无人区断网 & 首包超时熔断保底)：本地 Ollama 多模态引擎，守护 100% 离线存活红线。
- 支持 Web HUD 设置面板热修改、API Key 脱敏回显、留空保留原密钥、单槽位一键连通性测速及 JSON 持久化。
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from openai import AsyncOpenAI

from ..config import Settings

PROVIDER_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "aliyun_bailian",
        "label": "阿里百炼 (通义千问)",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "recommended_chat_model": "qwen-plus",
        "recommended_unified_model": "qwen-vl-max",
        "recommended_cheap_model": "qwen-turbo",
        "supports_vision_default": True,
        "hint": "全模态推荐 qwen-vl-plus / qwen-vl-max；纯文本省钱推荐 qwen-plus / qwen-turbo",
    },
    {
        "id": "volc_ark",
        "label": "火山方舟 (豆包)",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "recommended_chat_model": "doubao-seed-1-6-250615",
        "recommended_unified_model": "doubao-seed-1-6-250615",
        "recommended_cheap_model": "doubao-seed-1-6-flash-250615",
        "supports_vision_default": True,
        "hint": "豆包 1.6 原生统一多模态，一个模型通吃聊天、工具调用与车窗识雪山",
    },
    {
        "id": "zhipu_glm",
        "label": "智谱 GLM (含免费Flash)",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "recommended_chat_model": "glm-4-flash",
        "recommended_unified_model": "glm-4v-flash",
        "recommended_cheap_model": "glm-4-flash",
        "supports_vision_default": False,
        "hint": "glm-4-flash 与 glm-4v-flash 官方免费额度极高，非常适合后台提炼或低成本对话",
    },
    {
        "id": "siliconflow",
        "label": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "recommended_chat_model": "Qwen/Qwen2.5-72B-Instruct",
        "recommended_unified_model": "Qwen/Qwen2.5-VL-72B-Instruct",
        "recommended_cheap_model": "Qwen/Qwen2.5-7B-Instruct",
        "supports_vision_default": True,
        "hint": "聚合多种开源模型，7B/9B 小模型常年免费，72B-VL 按需看图成本极低",
    },
    {
        "id": "deepseek",
        "label": "DeepSeek 官方",
        "base_url": "https://api.deepseek.com/v1",
        "recommended_chat_model": "deepseek-chat",
        "recommended_unified_model": "deepseek-chat",
        "recommended_cheap_model": "deepseek-chat",
        "supports_vision_default": False,
        "hint": "纯文本接梗与工具调用性价比高；因官方不支持传图，看图建议搭配其他视觉模型或本地 Qwen3.5",
    },
    {
        "id": "gemini_openai",
        "label": "Google Gemini (OpenAI兼容)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "recommended_chat_model": "gemini-2.5-flash",
        "recommended_unified_model": "gemini-2.5-flash",
        "recommended_cheap_model": "gemini-2.5-flash-lite",
        "supports_vision_default": True,
        "hint": "原生全模态极速响应，车内有海外代理时可一把 Key 通吃全任务",
    },
    {
        "id": "custom_openai",
        "label": "自定义 OpenAI 兼容网关",
        "base_url": "https://api.openai.com/v1",
        "recommended_chat_model": "gpt-4o-mini",
        "recommended_unified_model": "gpt-4o",
        "recommended_cheap_model": "gpt-4o-mini",
        "supports_vision_default": True,
        "hint": "支持 OpenRouter、OneAPI、NewAPI、vLLM、LM Studio 等任意标准 /v1 接口",
    },
]


def _mask_secret(secret: str) -> str:
    s = (secret or "").strip()
    if not s or s.startswith(("sk-your-", "your-")):
        return ""
    if len(s) <= 8:
        return "****" + s[-2:]
    return f"{s[:4]}****{s[-4:]}"


def _is_valid_key(secret: str, base_url: str = "") -> bool:
    if _is_local_url(base_url):
        return True
    s = (secret or "").strip()
    return bool(s and not s.startswith(("sk-your-", "your-")))


def _is_local_url(url: str) -> bool:
    u = (url or "").lower()
    return (
        ("127.0.0.1" in u)
        or ("localhost" in u)
        or ("host.docker.internal" in u)
        or (":11434" in u)
        or ("192.168." in u)
        or ("10." in u)
        or ("172." in u)
    )


def _same_origin_host(u1: str, u2: str) -> bool:
    try:
        h1 = urlparse(u1).netloc.lower()
        h2 = urlparse(u2).netloc.lower()
        return bool(h1 and h1 == h2)
    except Exception:
        return False


DOMESTIC_DIRECT_DOMAINS = (
    "aliyuncs.com",
    "volces.com",
    "volcengine.com",
    "deepseek.com",
    "siliconflow.cn",
    "bigmodel.cn",
    "baidubce.com",
    "moonshot.cn",
    "minimaxi.com",
)


def _needs_system_proxy(base_url: str) -> bool:
    """国内主流云厂商直连免绕行代理；海外网关及自定义网关 (如 OpenAI / Gemini / OpenRouter) 自动走系统代理加速。"""
    u = (base_url or "").lower()
    if _is_local_url(u):
        return False
    return not any(d in u for d in DOMESTIC_DIRECT_DOMAINS)


def _should_disable_reasoning(model_name: str) -> bool:
    m = (model_name or "").lower()
    if m in ("deepseek-chat", "gpt-4o", "gpt-4o-mini"):
        return False
    return any(k in m for k in ("qwen3", "flash", "v4", "seed-1-6", "gemini-2.5", "reasoner"))


def _guess_provider_label(base_url: str) -> str:
    u = (base_url or "").lower()
    if "dashscope.aliyuncs.com" in u:
        return "阿里百炼"
    if "volces.com" in u:
        return "火山豆包"
    if "deepseek.com" in u:
        return "DeepSeek"
    if "siliconflow.cn" in u:
        return "硅基流动"
    if "bigmodel.cn" in u:
        return "智谱GLM"
    if "googleapis.com" in u:
        return "Gemini"
    if "openrouter.ai" in u:
        return "OpenRouter"
    if _is_local_url(u):
        return "本地引擎"
    return "云端兼容接口"


@dataclass
class ResolvedLLMEndpoint:
    task: str
    base_url: str
    api_key: str
    model: str
    provider_label: str
    is_local: bool
    supports_vision: bool
    enable_tools: bool
    timeout_sec: float


class LLMRouterManager:
    """持久化与运行时热更新的多任务大模型路由配置中心。"""

    def __init__(self, cfg: Settings, store_path: Path | None = None) -> None:
        self.cfg = cfg
        self.store_path = store_path or (cfg.trips_dir / "llm_routing.json")
        self._lock = threading.Lock()
        self._state: dict[str, Any] = self._build_initial_from_env()
        self._load_persisted()

    def _build_initial_from_env(self) -> dict[str, Any]:
        raw_chat_key = self.cfg.llm_chat_api_key or self.cfg.deepseek_api_key
        env_chat_key = raw_chat_key.strip() if _is_valid_key(raw_chat_key) else ""

        raw_vis_key = self.cfg.llm_vision_api_key or self.cfg.vlm_api_key
        env_vis_key = raw_vis_key.strip() if _is_valid_key(raw_vis_key) else ""

        raw_bg_key = self.cfg.llm_bg_api_key
        env_bg_key = raw_bg_key.strip() if _is_valid_key(raw_bg_key) else ""

        # 仅当旧版 DEEPSEEK_* 真正填了有效 Key 时才回退旧 URL，否则一律使用全新通用 LLM_CHAT_* 模板
        use_legacy_chat = (not self.cfg.llm_chat_api_key) and bool(
            self.cfg.deepseek_api_key and _is_valid_key(self.cfg.deepseek_api_key)
        )
        chat_url = (
            (self.cfg.deepseek_base_url if use_legacy_chat else self.cfg.llm_chat_base_url).strip()
            or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        )
        chat_model = (
            (self.cfg.deepseek_model if use_legacy_chat else self.cfg.llm_chat_model).strip()
            or "qwen-vl-plus"
        )
        # 仅官方 api.deepseek.com 的旧版 deepseek-chat / deepseek-reasoner 为纯文本；新型全模态模型如 deepseek-v4.1-flash 等完全遵循配置项
        is_legacy_pure_text_ds = ("api.deepseek.com" in chat_url.lower()) and (
            chat_model.lower() in ("deepseek-chat", "deepseek-reasoner")
        )
        supports_vis = False if is_legacy_pure_text_ds else bool(self.cfg.llm_chat_supports_vision)

        vis_mode = self.cfg.llm_vision_mode.strip() or ("custom" if env_vis_key else "inherit_chat")
        vis_url = (
            self.cfg.llm_vision_base_url.strip()
            or self.cfg.vlm_base_url.strip()
            or "https://ark.cn-beijing.volces.com/api/v3"
        )
        vis_model = (
            self.cfg.llm_vision_model.strip()
            or self.cfg.vlm_model.strip()
            or "doubao-seed-1-6-250615"
        )

        bg_mode = self.cfg.llm_bg_mode.strip() or ("custom" if env_bg_key else "local_only")
        bg_url = self.cfg.llm_bg_base_url.strip() or "https://open.bigmodel.cn/api/paas/v4"
        bg_model = self.cfg.llm_bg_model.strip() or "glm-4-flash"
        local_model = (self.cfg.ollama_model or self.cfg.ollama_text_model or "qwen3.5:9b").strip()

        return {
            "chat": {
                "mode": self.cfg.llm_chat_mode.strip() or "cloud",
                "provider_label": _guess_provider_label(chat_url),
                "base_url": chat_url,
                "api_key": env_chat_key,
                "model": chat_model,
                "supports_vision": supports_vis,
                "enable_tools": True,
            },
            "vision": {
                "mode": vis_mode,
                "provider_label": _guess_provider_label(vis_url),
                "base_url": vis_url,
                "api_key": env_vis_key,
                "model": vis_model,
            },
            "background": {
                "mode": bg_mode,
                "provider_label": _guess_provider_label(bg_url),
                "base_url": bg_url,
                "api_key": env_bg_key,
                "model": bg_model,
            },
            "scout": {
                "mode": "local_only",
                "provider_label": "本地离线引擎",
                "base_url": self.cfg.ollama_base_url.strip() or "http://127.0.0.1:11434/v1",
                "api_key": "",
                "model": local_model,
            },
            "offline": {
                "base_url": self.cfg.ollama_base_url.strip() or "http://127.0.0.1:11434/v1",
                "api_key": "ollama",
                "model": local_model,
                "first_token_timeout_sec": float(self.cfg.llm_first_token_timeout_sec or 6.0),
            },
        }

    def _load_persisted(self) -> None:
        if not self.store_path.exists():
            return
        try:
            saved = json.loads(self.store_path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                return
            env_seed = self._build_initial_from_env()
            for slot in ("chat", "vision", "background", "scout", "offline"):
                s_patch = saved.get(slot)
                if isinstance(s_patch, dict):
                    # 若之前持久化的 JSON 里未填 API Key，而用户后来直接在 .env 填了新 Key，自动以 .env 新配置为准
                    if slot in ("chat", "vision", "background") and not s_patch.get("api_key") and env_seed[slot].get("api_key"):
                        continue
                    self._state[slot].update(s_patch)
        except Exception:
            pass

    def _save_persisted(self) -> None:
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            self.store_path.write_text(
                json.dumps(self._state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    @property
    def first_token_timeout_sec(self) -> float:
        with self._lock:
            val = float(self._state["offline"].get("first_token_timeout_sec", 2.2))
        return max(0.8, min(15.0, val))

    @property
    def offline_base_url(self) -> str:
        with self._lock:
            return str(self._state["offline"].get("base_url") or self.cfg.ollama_base_url).strip()

    @property
    def offline_preferred_model(self) -> str:
        with self._lock:
            return str(self._state["offline"].get("model") or self.cfg.ollama_text_model).strip()

    def has_any_cloud_task_configured(self) -> bool:
        """判断是否至少有一个任务启用了有效的云端接口（决定是否需要外网 RTT 探测）。"""
        with self._lock:
            ch = self._state["chat"]
            vi = self._state["vision"]
            bg = self._state["background"]
            sc = self._state["scout"]
            chat_cloud = ch.get("mode") == "cloud" and _is_valid_key(ch.get("api_key", ""), ch.get("base_url", ""))
            vis_cloud = vi.get("mode") == "custom" and _is_valid_key(
                vi.get("api_key", "") or (ch.get("api_key", "") if _same_origin_host(vi.get("base_url", ""), ch.get("base_url", "")) else ""),
                vi.get("base_url", ""),
            )
            bg_cloud = bg.get("mode") == "custom" and _is_valid_key(
                bg.get("api_key", "") or (ch.get("api_key", "") if _same_origin_host(bg.get("base_url", ""), ch.get("base_url", "")) else ""),
                bg.get("base_url", ""),
            )
            sc_cloud = sc.get("mode") == "custom" and _is_valid_key(
                sc.get("api_key", "") or (ch.get("api_key", "") if _same_origin_host(sc.get("base_url", ""), ch.get("base_url", "")) else ""),
                sc.get("base_url", ""),
            )
        return bool(chat_cloud or vis_cloud or bg_cloud or sc_cloud)

    def get_diagnostics_summary(self, ollama_ready: bool, resolved_local_model: str) -> dict[str, Any]:
        """供发车自检模块读取的通用模型就绪摘要（不再硬编码任何单一厂商名称）。"""
        with self._lock:
            ch = dict(self._state["chat"])
            vi = dict(self._state["vision"])
            bg = dict(self._state["background"])

        local_m = resolved_local_model or self.offline_preferred_model
        chat_key_ok = _is_valid_key(ch.get("api_key", ""), ch.get("base_url", ""))

        # 1. 主力对话任务状态
        if ch.get("mode") == "local_only":
            chat_info = {
                "status": "ready" if ollama_ready else "missing",
                "badge": f"纯本地零费用 ({local_m})" if ollama_ready else "本地引擎未启动",
                "detail": "已配置日常对话直接走本地离线大模型，零云端 Token 消耗",
                "fix_hint": "" if ollama_ready else "请启动本地 Ollama 或在模型路由设置中切换为云端接口",
                "short_gap": "" if ollama_ready else "本地大模型未启动",
            }
        elif chat_key_ok and ch.get("model"):
            lbl = ch.get("provider_label") or _guess_provider_label(ch.get("base_url", ""))
            vis_tag = " · 原生全模态" if ch.get("supports_vision") else " · 纯文本高性价比"
            chat_info = {
                "status": "ready",
                "badge": f"{lbl} ({str(ch['model'])[:18]})",
                "detail": f"L1/L2 有网使用 {ch['model']}{vis_tag}，断网/超时自动切本地 {local_m}",
                "fix_hint": "",
                "short_gap": "",
            }
        else:
            chat_info = {
                "status": "degraded",
                "badge": f"未配云端Key (走本地 {local_m})" if ollama_ready else "待配置接口参数",
                "detail": "尚未填写云端对话模型 API Key，当前自动由本地模型全权应答",
                "fix_hint": "点击面板上方『🧠 大模型路由设置』可配置任意 OpenAI 兼容模型，或设为纯本地模式消除提醒",
                "short_gap": "云端对话模型Key未配(若仅用本地可在设置切为纯本地)",
            }

        # 2. 车窗视觉任务状态
        v_mode = vi.get("mode", "inherit_chat")
        if v_mode == "local_only":
            vision_info = {
                "status": "ready" if ollama_ready else "degraded",
                "badge": f"本地免费看图 ({local_m})",
                "detail": "车窗拍照固定由本地多模态模型识别，零云端视觉流量与费用",
                "fix_hint": "",
                "short_gap": "",
            }
        elif v_mode == "inherit_chat":
            if ch.get("mode") == "cloud" and chat_key_ok and ch.get("supports_vision"):
                lbl = ch.get("provider_label") or _guess_provider_label(ch.get("base_url", ""))
                vision_info = {
                    "status": "ready",
                    "badge": f"复用主模型 ({str(ch['model'])[:16]})",
                    "detail": "与日常对话共用同一个原生多模态模型，无需维护第二把 API Key",
                    "fix_hint": "",
                    "short_gap": "",
                }
            elif ch.get("mode") == "local_only" and ollama_ready:
                vision_info = {
                    "status": "ready",
                    "badge": f"复用本地多模态 ({local_m})",
                    "detail": "跟随主模型使用本地多模态引擎识别车窗风景",
                    "fix_hint": "",
                    "short_gap": "",
                }
            else:
                reason = "当前主模型设为纯文本不支持看图" if chat_key_ok else "主模型未配云端 Key"
                vision_info = {
                    "status": "ready" if ollama_ready else "degraded",
                    "badge": f"自动回退本地视觉 ({local_m})" if ollama_ready else "待配多模态模型",
                    "detail": f"{reason}，车窗拍照已自动交由本地 {local_m} 免费多模态识别",
                    "fix_hint": "" if ollama_ready else "在『🧠 大模型路由设置』将主模型换为多模态模型，或单独指定视觉模型",
                    "short_gap": "" if ollama_ready else "视觉看图模型未就绪",
                }
        else:  # custom
            eff_v_key = vi.get("api_key", "") or (
                ch.get("api_key", "") if _same_origin_host(vi.get("base_url", ""), ch.get("base_url", "")) else ""
            )
            if _is_valid_key(eff_v_key, vi.get("base_url", "")) and vi.get("model"):
                lbl = vi.get("provider_label") or _guess_provider_label(vi.get("base_url", ""))
                vision_info = {
                    "status": "ready",
                    "badge": f"独立视觉 ({str(vi['model'])[:16]})",
                    "detail": f"仅在拍照看窗外时按需调用 {lbl} {vi['model']}，平时纯聊天不花视觉费用",
                    "fix_hint": "",
                    "short_gap": "",
                }
            else:
                vision_info = {
                    "status": "degraded",
                    "badge": "独立视觉Key未填 (走本地)",
                    "detail": f"独立视觉槽尚未填妥 API Key，拍照暂时回退本地 {local_m}",
                    "fix_hint": "在『🧠 大模型路由设置』补齐视觉模型 Key，或改为『复用对话主模型』",
                    "short_gap": "独立视觉模型Key未填",
                }

        return {"chat": chat_info, "vision": vision_info, "background_mode": bg.get("mode", "local_only")}

    def to_public_dict(self, installed_local_models: list[str] | None = None) -> dict[str, Any]:
        """输出前端设置界面所需的完整脱敏配置与厂商快捷模板。"""
        with self._lock:
            ch = dict(self._state["chat"])
            vi = dict(self._state["vision"])
            bg = dict(self._state["background"])
            sc = dict(self._state["scout"])
            of = dict(self._state["offline"])

        def _sanitize_slot(slot_dict: dict[str, Any]) -> dict[str, Any]:
            raw_k = str(slot_dict.get("api_key") or "")
            out = {k: v for k, v in slot_dict.items() if k != "api_key"}
            out["has_api_key"] = _is_valid_key(raw_k, str(slot_dict.get("base_url") or ""))
            out["api_key_masked"] = _mask_secret(raw_k)
            return out

        return {
            "templates": PROVIDER_TEMPLATES,
            "installed_local_models": installed_local_models or [],
            "slots": {
                "chat": _sanitize_slot(ch),
                "vision": _sanitize_slot(vi),
                "background": _sanitize_slot(bg),
                "scout": _sanitize_slot(sc),
                "offline": _sanitize_slot(of),
            },
        }

    def update_from_payload(self, payload: dict[str, Any]) -> None:
        """热更新任意任务槽的模型配置并持久化至磁盘（空 api_key 自动保留原存储密钥，防止脱敏覆盖）。"""
        slots_in = payload.get("slots") if isinstance(payload.get("slots"), dict) else payload
        if not isinstance(slots_in, dict):
            return

        with self._lock:
            for slot_name in ("chat", "vision", "background", "scout", "offline"):
                patch = slots_in.get(slot_name)
                if not isinstance(patch, dict):
                    continue
                target = self._state[slot_name]
                old_url = str(target.get("base_url") or "")

                for field in ("mode", "base_url", "model", "provider_label"):
                    if field in patch and patch[field] is not None:
                        target[field] = str(patch[field]).strip()

                new_url = str(target.get("base_url") or "")
                host_changed = bool(old_url and new_url and not _same_origin_host(old_url, new_url))

                if "base_url" in patch and not patch.get("provider_label"):
                    target["provider_label"] = _guess_provider_label(new_url)

                if slot_name == "chat":
                    if "supports_vision" in patch:
                        target["supports_vision"] = bool(patch["supports_vision"])
                    if "enable_tools" in patch:
                        target["enable_tools"] = bool(patch["enable_tools"])

                if slot_name == "offline" and "first_token_timeout_sec" in patch:
                    try:
                        t_val = float(patch["first_token_timeout_sec"])
                        target["first_token_timeout_sec"] = round(max(0.8, min(15.0, t_val)), 2)
                    except Exception:
                        pass

                # 密钥安全合并：显式传 clear_api_key=True 才清空；传了非脱敏新串才覆盖；若切换了不同域名且未传新 Key 则清空旧域名密钥避免串台
                if patch.get("clear_api_key") is True:
                    target["api_key"] = ""
                elif "api_key" in patch:
                    new_k = str(patch.get("api_key") or "").strip()
                    if new_k and "****" not in new_k:
                        target["api_key"] = new_k
                    elif host_changed:
                        target["api_key"] = ""
                elif host_changed:
                    target["api_key"] = ""

            self._save_persisted()

    def resolve_local_endpoint(self, task: str, resolved_local_model: str = "") -> ResolvedLLMEndpoint:
        with self._lock:
            of = dict(self._state["offline"])
        base_url = str(of.get("base_url") or self.cfg.ollama_base_url).strip()
        model = (resolved_local_model or str(of.get("model") or self.cfg.ollama_text_model)).strip()
        api_key = str(of.get("api_key") or "ollama").strip() or "ollama"
        return ResolvedLLMEndpoint(
            task=task,
            base_url=base_url,
            api_key=api_key,
            model=model,
            provider_label="本地离线引擎",
            is_local=True,
            supports_vision=True,
            enable_tools=True,
            timeout_sec=18.0,
        )

    def resolve_cloud_endpoint(self, task: str, network_tier: str = "L1") -> ResolvedLLMEndpoint | None:
        """
        根据任务类型 (`chat` / `vision` / `background`) 与当前网况 (`L1` / `L2` / `L3`) 解析云端目标端点；
        若当前任务配置为 `local_only`、处于 `L3` 无网、或密钥未配妥，返回 `None` 指示直接走本地离线端点。
        """
        if network_tier == "L3":
            return None

        with self._lock:
            ch = dict(self._state["chat"])
            vi = dict(self._state["vision"])
            bg = dict(self._state["background"])
            timeout_sec = float(self._state["offline"].get("first_token_timeout_sec", 2.2))

        timeout_sec = max(0.8, min(15.0, timeout_sec))

        if task == "chat":
            if ch.get("mode") == "local_only":
                return None
            url = str(ch.get("base_url") or "").strip()
            key = str(ch.get("api_key") or "").strip()
            model = str(ch.get("model") or "").strip()
            if not (url and model and _is_valid_key(key, url)):
                return None
            return ResolvedLLMEndpoint(
                task="chat",
                base_url=url,
                api_key=key,
                model=model,
                provider_label=str(ch.get("provider_label") or _guess_provider_label(url)),
                is_local=_is_local_url(url),
                supports_vision=bool(ch.get("supports_vision", True)),
                enable_tools=bool(ch.get("enable_tools", True)) and (network_tier == "L1"),
                timeout_sec=timeout_sec,
            )

        if task == "vision":
            # AGENTS.md 红线：L2 极弱网 (1 格信号) 暂停向云端上传 80KB 图片防卡死，直接交由本地多模态模型零流量看图
            if network_tier != "L1":
                return None
            v_mode = vi.get("mode", "inherit_chat")
            if v_mode == "local_only":
                return None
            if v_mode == "inherit_chat":
                if ch.get("mode") != "cloud" or not ch.get("supports_vision", True):
                    return None
                url = str(ch.get("base_url") or "").strip()
                key = str(ch.get("api_key") or "").strip()
                model = str(ch.get("model") or "").strip()
                if not (url and model and _is_valid_key(key, url)):
                    return None
                return ResolvedLLMEndpoint(
                    task="vision",
                    base_url=url,
                    api_key=key,
                    model=model,
                    provider_label=str(ch.get("provider_label") or _guess_provider_label(url)),
                    is_local=_is_local_url(url),
                    supports_vision=True,
                    enable_tools=False,
                    timeout_sec=max(timeout_sec, 4.2),
                )
            # custom 独立视觉模型（若与 chat 同平台且未重复填 Key，自动共享 chat.api_key）
            url = str(vi.get("base_url") or "").strip()
            key = str(vi.get("api_key") or "").strip()
            if not key and _same_origin_host(url, str(ch.get("base_url") or "")):
                key = str(ch.get("api_key") or "").strip()
            model = str(vi.get("model") or "").strip()
            if not (url and model and _is_valid_key(key, url)):
                return None
            return ResolvedLLMEndpoint(
                task="vision",
                base_url=url,
                api_key=key,
                model=model,
                provider_label=str(vi.get("provider_label") or _guess_provider_label(url)),
                is_local=_is_local_url(url),
                supports_vision=True,
                enable_tools=False,
                timeout_sec=max(timeout_sec, 4.2),
            )

        if task == "background":
            if network_tier != "L1":
                return None
            b_mode = bg.get("mode", "local_only")
            if b_mode == "local_only":
                return None
            if b_mode == "inherit_chat":
                return self.resolve_cloud_endpoint("chat", network_tier="L1")
            url = str(bg.get("base_url") or "").strip()
            key = str(bg.get("api_key") or "").strip()
            if not key and _same_origin_host(url, str(ch.get("base_url") or "")):
                key = str(ch.get("api_key") or "").strip()
            model = str(bg.get("model") or "").strip()
            if not (url and model and _is_valid_key(key, url)):
                return None
            return ResolvedLLMEndpoint(
                task="background",
                base_url=url,
                api_key=key,
                model=model,
                provider_label=str(bg.get("provider_label") or _guess_provider_label(url)),
                is_local=_is_local_url(url),
                supports_vision=False,
                enable_tools=False,
                timeout_sec=6.0,
            )

        return None

    def resolve_scout_endpoint(self, network_tier: str = "L1", resolved_local_model: str = "") -> ResolvedLLMEndpoint:
        """
        解析第 5 任务槽 `scout`（后台视觉观察哨：超车/跟慢车/急刹看图 + 低频视觉找话题）：
        - 默认 `local_only` 优先调用本机免费 Ollama 多模态模型（如 `qwen3.5:9b`，零云端费用！）；
        - 若配置为 `inherit_chat` 或 `custom` 且处于 L1 良好网络，则调用对应云端视觉模型，断网无缝回退本机！
        """
        with self._lock:
            sc = dict(self._state["scout"])
            ch = dict(self._state["chat"])
            of = dict(self._state["offline"])

        sc_mode = str(sc.get("mode") or "local_only").strip()
        if network_tier == "L1" and sc_mode == "inherit_chat":
            cloud_vis = self.resolve_cloud_endpoint("vision", network_tier="L1")
            if cloud_vis is not None:
                return ResolvedLLMEndpoint(
                    task="scout",
                    base_url=cloud_vis.base_url,
                    api_key=cloud_vis.api_key,
                    model=cloud_vis.model,
                    provider_label=cloud_vis.provider_label,
                    is_local=cloud_vis.is_local,
                    supports_vision=True,
                    enable_tools=False,
                    timeout_sec=8.0,
                )
        elif network_tier == "L1" and sc_mode == "custom":
            url = str(sc.get("base_url") or "").strip()
            key = str(sc.get("api_key") or "").strip()
            if not key and _same_origin_host(url, str(ch.get("base_url") or "")):
                key = str(ch.get("api_key") or "").strip()
            model = str(sc.get("model") or "").strip()
            if url and model and _is_valid_key(key, url):
                return ResolvedLLMEndpoint(
                    task="scout",
                    base_url=url,
                    api_key=key or "ollama",
                    model=model,
                    provider_label=str(sc.get("provider_label") or _guess_provider_label(url)),
                    is_local=_is_local_url(url),
                    supports_vision=True,
                    enable_tools=False,
                    timeout_sec=8.0,
                )

        # 默认本机免费 Ollama 视觉观察哨（可独立指定 qwen3.5:9b / qwen3.5:4b / qwen3.5:2b）
        loc_url = str(of.get("base_url") or self.cfg.ollama_base_url or "http://127.0.0.1:11434/v1").strip()
        sc_local_model = str(sc.get("model") or "").strip()
        if not sc_local_model or (sc_mode == "custom" and not _is_local_url(str(sc.get("base_url") or ""))):
            sc_local_model = resolved_local_model or str(of.get("model") or "qwen3.5:9b").strip()
        return ResolvedLLMEndpoint(
            task="scout",
            base_url=loc_url,
            api_key=str(of.get("api_key") or "ollama").strip() or "ollama",
            model=sc_local_model,
            provider_label="本地视觉观察哨",
            is_local=True,
            supports_vision=True,
            enable_tools=False,
            timeout_sec=16.0,
        )

    async def test_slot_connectivity(
        self,
        slot: str,
        draft_slot: dict[str, Any] | None = None,
        resolved_local_model: str = "",
        draft_slots: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """在设置界面对指定任务槽执行一次极轻量 (<=12 tokens) 真实连通性与首包延迟测试。"""
        with self._lock:
            snap = {k: dict(v) for k, v in self._state.items()}

        def _merge_one(s_name: str, patch_d: dict[str, Any]) -> None:
            if s_name not in snap:
                return
            merged = dict(snap[s_name])
            for k, v in patch_d.items():
                if k == "clear_api_key" and v is True:
                    merged["api_key"] = ""
                elif k == "api_key":
                    s_val = str(v or "").strip()
                    if s_val and "****" not in s_val:
                        merged["api_key"] = s_val
                elif v is not None:
                    merged[k] = v
            snap[s_name] = merged

        if isinstance(draft_slots, dict):
            for s_k, s_v in draft_slots.items():
                if isinstance(s_v, dict):
                    _merge_one(s_k, s_v)
        if isinstance(draft_slot, dict):
            _merge_one(slot, draft_slot)

        ch = snap["chat"]
        target_cfg = snap.get(slot, snap["chat"])

        if slot == "offline" or target_cfg.get("mode") == "local_only":
            of = snap["offline"]
            url = str(of.get("base_url") or self.cfg.ollama_base_url).strip()
            key = str(of.get("api_key") or "ollama").strip() or "ollama"
            if slot == "scout" and str(target_cfg.get("model") or "").strip():
                model = str(target_cfg.get("model")).strip()
            else:
                model = str(of.get("model") or resolved_local_model or self.cfg.ollama_text_model).strip()
            is_loc = True
        elif slot in ("vision", "background", "scout") and target_cfg.get("mode") == "inherit_chat":
            if ch.get("mode") == "local_only":
                of = snap["offline"]
                url = str(of.get("base_url") or self.cfg.ollama_base_url).strip()
                key = str(of.get("api_key") or "ollama").strip() or "ollama"
                model = str(of.get("model") or resolved_local_model or self.cfg.ollama_text_model).strip()
                is_loc = True
            else:
                url = str(ch.get("base_url") or "").strip()
                key = str(ch.get("api_key") or "").strip()
                model = str(ch.get("model") or "").strip()
                is_loc = _is_local_url(url)
        else:
            url = str(target_cfg.get("base_url") or "").strip()
            key = str(target_cfg.get("api_key") or "").strip()
            if not key and slot in ("vision", "background", "scout") and _same_origin_host(url, str(ch.get("base_url") or "")):
                key = str(ch.get("api_key") or "").strip()
            model = str(target_cfg.get("model") or "").strip()
            is_loc = _is_local_url(url)

        if not url or not model:
            return {"ok": False, "error": "请先填写 Base URL 与模型名称"}
        if not _is_valid_key(key, url):
            return {"ok": False, "error": "请先填写有效的 API Key"}

        t0 = time.monotonic()
        try:
            use_proxy = _needs_system_proxy(url)
            async with httpx.AsyncClient(trust_env=use_proxy, timeout=9.0) as hc:
                client = AsyncOpenAI(api_key=key or "ollama", base_url=url, http_client=hc, max_retries=0)
                kwargs: dict[str, Any] = {
                    "model": model,
                    "messages": [{"role": "user", "content": "请只回复OK两个字母"}],
                    "temperature": 0.1,
                    "max_tokens": 16,
                }
                if _should_disable_reasoning(model):
                    kwargs["reasoning_effort"] = "none"
                try:
                    resp = await client.chat.completions.create(**kwargs)
                except Exception as first_err:
                    if "reasoning_effort" in kwargs and "400" in str(first_err):
                        kwargs.pop("reasoning_effort", None)
                        resp = await client.chat.completions.create(**kwargs)
                    else:
                        raise
                latency_ms = int((time.monotonic() - t0) * 1000)
                preview = (resp.choices[0].message.content or "").strip()[:24]
                return {
                    "ok": True,
                    "latency_ms": latency_ms,
                    "model": model,
                    "provider_label": _guess_provider_label(url),
                    "reply_preview": preview or "OK",
                }
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            err_str = str(exc)
            if len(err_str) > 96:
                err_str = err_str[:96] + "..."
            return {"ok": False, "latency_ms": latency_ms, "model": model, "error": err_str}
