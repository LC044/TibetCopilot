"""
TibetCopilot 座舱具身控制工具集 (Cockpit AI Tool Registry)：
向云端 DeepSeek-V3 与本地 Ollama Qwen3.5 统一暴露标准 OpenAI Function Calling 工具，实现全程零触屏语音控制：
1. switch_avatar_model: 切换 11 款离线 Live2D 男女角色 / 萌宠 / 流浪地球 MOSS 550W 核心
2. switch_voice_preset: 切换 6 款真人级男女声线与 MOSS 科幻滤波男低音
3. switch_companion_personality: 切换 5 种聊天性格风格 (元气灵动 / 温柔治愈 / 搞笑损友 / 沉稳老司机 / MOSS科幻领航) 及险段自动MOSS开关
4. trigger_avatar_gesture: 控制屏幕数字人做出挥手打招呼或卖萌/招牌特效动作
5. run_system_preflight_check: 实时执行 8 大模块发车就绪度自检并汇报未配好的接口
6. search_ahead_places: 检索 G318 前方垭口、加油站、医院、供氧酒店
7. remember_companion_fact: 记录车主偏好、身体高反基线或共同梗
8. toggle_quiet_mode: 开启或解除静默护航模式
"""

from __future__ import annotations

from typing import Any

AVATAR_CATALOG: dict[str, dict[str, str]] = {
    "hiyori": {"name": "小豆(桃濑日和)", "gender": "female", "recommended_voice": "xiaoyi", "desc": "温暖双马尾邻家少女"},
    "hoshino_ai": {"name": "星野爱", "gender": "female", "recommended_voice": "xiaoyi", "desc": "星眸璀璨元气偶像少女"},
    "senko": {"name": "仙狐小姐", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "毛茸茸金发狐耳治愈少女"},
    "mao_pro": {"name": "星瞳(Mao)", "gender": "female", "recommended_voice": "xiaoyi", "desc": "虹色星星眼魔法小魔女"},
    "haru": {"name": "小春(Haru)", "gender": "female", "recommended_voice": "xiaoxiao", "desc": "黑长直知性温柔学姐"},
    "natori": {"name": "名取飒马", "gender": "male", "recommended_voice": "yunjian", "desc": "帅气西装绅士领航官"},
    "zhongli": {"name": "钟离先生", "gender": "male", "recommended_voice": "yunjian", "desc": "儒雅博学沉稳国风男先生"},
    "gongzi": {"name": "公子·达达利亚", "gender": "male", "recommended_voice": "yunxi", "desc": "飒爽热血少年武人兄弟"},
    "mark": {"name": "阿凯(Mark)", "gender": "male", "recommended_voice": "yunxi", "desc": "阳光憨萌卡通大男孩"},
    "wanko": {"name": "汪仔(柴犬)", "gender": "special", "recommended_voice": "xiaoni", "desc": "呆萌摇头护航小柴犬"},
    "moss_core": {"name": "MOSS(550W)", "gender": "moss", "recommended_voice": "moss", "desc": "流浪地球550W量子红眼领航核心"},
}

PERSONALITY_CATALOG: dict[str, dict[str, str]] = {
    "lively_cute": {
        "label": "元气灵动",
        "directive": "【性格设定：元气灵动派】活泼机灵、热情开朗、充满感染力，像精力充沛的年轻旅伴一样自然接话鼓励。",
    },
    "gentle_healing": {
        "label": "温柔治愈",
        "directive": "【性格设定：温柔治愈派】语气温柔细腻、体贴包容、极富共情力，擅长安抚高原长途驾驶的疲惫与紧张。",
    },
    "witty_roast": {
        "label": "搞笑损友",
        "directive": "【性格设定：搞笑毒舌损友派】幽默风趣、反应快爱接梗，可以用老铁死党间轻松善意的调侃吐槽帮车主提神解困（绝不冒犯，安全提示依然靠谱）。",
    },
    "calm_veteran": {
        "label": "沉稳博学",
        "directive": "【性格设定：沉稳博学老司机】淡定从容、见多识广、言简意赅，对川藏地理人文与高原控车胸有成竹，给人满满安全感。",
    },
    "moss_scifi": {
        "label": "MOSS科幻",
        "directive": "【性格设定：流浪地球MOSS科幻领航官】绝对理性、冷峻克制、精密通告，带550W标志性冷幽默哲理（如“道路千万条，安全第一条”“让人类永远保持理智确实是一种奢求”）。",
    },
}

COCKPIT_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "switch_avatar_model",
            "description": (
                "当车主想更换副驾屏幕上的人物形象/角色模型（如换男生、换女生、换小狗柴犬、换钟离/公子/星野爱/仙狐/桃濑日和/名取飒马/MOSS红眼核心）时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "avatar_id": {
                        "type": "string",
                        "enum": list(AVATAR_CATALOG.keys()),
                        "description": (
                            "目标形象ID: hiyori(小豆/桃濑日和-邻家少女), hoshino_ai(星野爱-偶像少女), senko(仙狐小姐-治愈狐耳), "
                            "mao_pro(星瞳Mao-魔法少女), haru(小春-温柔学姐), natori(名取飒马-西装绅士男), zhongli(钟离-沉稳国风男), "
                            "gongzi(公子达达利亚-热血少年男), mark(阿凯-阳光卡通男孩), wanko(汪仔-呆萌柴犬小狗), moss_core(流浪地球MOSS红眼核心)"
                        ),
                    },
                },
                "required": ["avatar_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "switch_voice_preset",
            "description": "当车主想切换说话音色/声音（如换女声、男声、陕西西安口音、温柔声音、流浪地球MOSS科幻声音）时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "voice_preset": {
                        "type": "string",
                        "enum": ["xiaoyi", "xiaoxiao", "xiaoni", "yunxi", "yunjian", "moss"],
                        "description": (
                            "xiaoyi(元气甜美少女音-晓伊), xiaoxiao(自然温柔女声-晓晓), xiaoni(陕西西安俏皮女声-晓妮), "
                            "yunxi(阳光爽朗少年男声-云希), yunjian(沉稳磁性成熟男声-云健), moss(流浪地球MOSS 550W科幻机载男低音)"
                        ),
                    }
                },
                "required": ["voice_preset"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "switch_companion_personality",
            "description": (
                "当车主想切换副驾AI的聊天性格/人设风格（如活泼可爱、温柔治愈、搞笑损友吐槽、沉稳老司机、MOSS冷酷科幻风），"
                "或开启/关闭『高危险段自动切换MOSS接管』时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "personality": {
                        "type": "string",
                        "enum": list(PERSONALITY_CATALOG.keys()),
                        "description": (
                            "lively_cute(元气灵动活泼), gentle_healing(温柔治愈知心), witty_roast(搞笑吐槽损友), "
                            "calm_veteran(沉稳博学老司机), moss_scifi(流浪地球MOSS高冷科幻领航官)"
                        ),
                    },
                    "auto_moss_hazard": {
                        "type": "boolean",
                        "description": "可选：是否开启进入高危暗冰垭口/急弯时自动由MOSS接管语音预警",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trigger_avatar_gesture",
            "description": "当车主让副驾角色挥手打招呼、卖个萌、比个心/亮星星眼或做个动作时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "gesture": {
                        "type": "string",
                        "enum": ["greeting", "special"],
                        "description": "greeting(挥手微笑打招呼) 或 special(卖萌/星星眼/角色招牌特效动作)",
                    }
                },
                "required": ["gesture"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_system_preflight_check",
            "description": "当车主询问发车自检、系统各模块就绪状态、还有哪些API接口或硬件没配好时调用。",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_ahead_places",
            "description": "查询周边或G318前方指定公里内的92号加油站(gas_92)、医院(hospital)、供氧酒店(oxygen_hotel)、垭口(pass)、城镇(town)或任意POI关键词(如充电站/川菜馆/修车厂，有网时自动融合高德地图实时周边POI)",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["all", "pass", "town", "gas_92", "hospital", "oxygen_hotel", "viewpoint"],
                    },
                    "keyword": {
                        "type": "string",
                        "description": "可选，高德周边POI搜索词，例如：加油站、医院、酒店、充电站、面馆",
                    },
                    "max_km": {"type": "number", "default": 50},
                },
                "required": ["category"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_live_weather_and_location",
            "description": "当车主询问当前具体所在街道位置、当地实时天气气温，或查询沿途某城市(如西安、康定、理塘、林芝、拉萨)实时天气时调用高德实况接口。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_city": {
                        "type": "string",
                        "description": "要查天气的城市/县城名(如'康定市'、'理塘县'、'拉萨市')；若查当前车所在位置与当地天气则传空字符串或'当前'",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember_companion_fact",
            "description": "当车主提到个人偏好、身体基线或给车起外号/诞生共同梗时写入长期记忆",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": ["user_preference", "health_baseline", "inside_joke"]},
                    "mem_key": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["category", "mem_key", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "toggle_quiet_mode",
            "description": "车主希望专心开山路、暂时不要主动闲聊，或恢复正常聊天时调用（传0表示解除静音）",
            "parameters": {
                "type": "object",
                "properties": {"duration_minutes": {"type": "integer", "default": 30}},
                "required": ["duration_minutes"],
            },
        },
    },
]
