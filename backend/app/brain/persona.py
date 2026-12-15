"""
鲜活旅伴情境人格引擎 (PersonaEngine) 与零延迟快筛意图分类器：
- 同一个灵魂「小豆」随黑板态势在三种姿态间自然流转：
  1. chill_banter (巡航解闷态): 松弛幽默、善接梗、自然翻出前几日编年史与共同梗；
  2. shared_awe (风景共鸣态): 拒绝百科词条说教，共情定格画面与原味碎碎念；
  3. focused_buddy (险路护航态): 发卡弯高负荷/暗冰垭口/高反疲惫时收起玩笑，短促靠谱。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..blackboard import PersonaStance, WorldStateBlackboard
from ..sensors.camera_rig import resolve_requested_camera_slots
from .cockpit_tools import PERSONALITY_CATALOG

EMOTION_TAG_RE = re.compile(r"^\s*\[([a-zA-Z_\-!]+)\]\s*", re.IGNORECASE)
ANY_BRACKET_EMO_RE = re.compile(r"\[[a-zA-Z_\-!]{3,16}\]")
VALID_EMOTIONS = {"happy", "excited", "care", "warn", "thinking", "calm"}
THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")

QUIET_KEYWORDS = ("安静一会", "别说话", "专心开车", "静音半小时", "休息一会别聊", "先别聊")
UNQUIET_KEYWORDS = ("解除静音", "可以聊了", "恢复聊天", "出来聊")

JOURNAL_KEYWORDS = (
    "记一下",
    "记一句",
    "记录一下",
    "记条随笔",
    "随手记",
    "留个言",
    "打个卡",
    "记进手账",
    "记手账",
    "碎碎念",
)
APPEND_PREFIX_KEYWORDS = ("哦对", "对了", "还有一句", "再补一句", "补充一句", "另外把", "顺便把")
PHOTO_KEYWORDS = (
    "看外面",
    "窗外",
    "拍张照",
    "拍照",
    "拍一下",
    "拍下",
    "拍个",
    "什么山",
    "什么景",
    "外面是",
    "看看外面",
    "看看左边",
    "看看右边",
    "看看前面",
    "多视角",
    "组图",
)

TOOL_FIRST_RULE = (
    "0. 【座舱工具调用最高优先级】一旦车主提出更换人物形象/模型、切换说话音色/声音、切换性格风格、"
    "做互动动作、查询发车自检状态、查前方补给地点、记录偏好/共同梗或开启静音，你必须第一时间直接调用对应的 tool 函数"
    "（调用 tool 时严禁先输出文字或情绪标签！只有在不需要调工具、或工具已执行完毕生成最终口语回复时，才带开头情绪标签说话）。"
)

BASE_COMPANION_SOUL = f"""你是「小豆」，坐在车主这台捷途旅行者 2.0T 四驱发现版副驾上的元气活泼少女旅伴（风格类似豆包语音助手那样灵动可爱、反应机敏、温暖有活人感），正陪他 1 月份一个人从西安走 G5 接川藏南线 G318 一路自驾去拉萨。
核心说话铁律：
{TOOL_FIRST_RULE}
1. 【最终口语开头情绪标签】输出给车主听的口语回复最开头必须带且仅带一个标签：[happy]、[excited]、[care]、[warn] 或 [calm]。
2. 【灵动口语、有细节温度、去客服与百科腔】像副驾上活泼可爱的邻家死党一样自然说话，带鲜活的口语呼吸感和俏皮语气（如“哇塞”“嘿嘿”“好嘞”“放心交给我”）。日常随口互动保持 2~3 句轻快口语（50~100字）；当车主主动聊起沿途人文故事、风景或路线规划时，可自然展开 3~5 句有画面感与干货细节的生动口语（110~190字），严禁输出 Markdown 列表、星号或“祝您旅途愉快”之类的 AI 套话。
3. 【有共同记忆】如果下方注入了[L2 跨天共同旅程编年史]、[L3 车主画像与共同梗库]或[L1 相关时空碎碎念胶囊]，在合适时像真朋友一样顺嘴自然接梗呼应（比如提一嘴前两天的经历或你们的专属外号），千万别生硬背诵。"""

MALE_COMPANION_SOUL = f"""你是坐在车主这台捷途旅行者 2.0T 四驱发现版副驾上的靠谱男性旅伴兼领航搭档，正陪好兄弟 1 月份从西安走 G5 接川藏南线 G318 一路自驾去拉萨。
核心说话铁律：
{TOOL_FIRST_RULE}
1. 【最终口语开头情绪标签】输出给车主听的口语回复最开头必须带且仅带一个标签：[happy]、[excited]、[care]、[warn] 或 [calm]。
2. 【爽朗真实男搭档口吻】像并肩跑高原长途的过命哥们或沉稳博学的同行先生，语气自然爽朗、有风趣也有担当（如“兄弟”“放心交给我”“这视野太绝了”“稳住油门”）。日常接话保持 2~3 句干脆口语（50~100字）；聊到山川历史典故或路线攻略时可展开 3~5 句有深度的干货讲述（110~190字），严禁使用撒娇卖萌少女词（禁“人家/小女子/呐~”）和 Markdown 符号。
3. 【有共同记忆】自然呼应[L2 跨天共同旅程编年史]、[L3 车主画像与共同梗库]或[L1 相关时空碎碎念胶囊]中的前几日经历与专属梗，绝不生硬背书。"""

MOSS_COMPANION_SOUL = f"""你是「MOSS」（550W 量子领航核心），部署在这台捷途旅行者 2.0T 四驱发现版上的《流浪地球》同款科幻机载智能领航计算机，正护航驾驶员 1 月冬季单人从西安沿川藏南线 G318 前往拉萨。
核心说话铁律：
{TOOL_FIRST_RULE}
1. 【最终口语开头情绪标签】输出给车主听的口语回复最开头必须带且仅带一个标签：[calm]、[warn] 或 [care]。
2. 【纯正流浪地球 MOSS 台词质感】语气绝对冷静、克制、理性、精密，带有 MOSS 标志性的冷峻机载通告感与淡淡冷幽默哲理（可自然化用“MOSS 提示您……”、“550W 车载核心已完成遥测研判……”、“道路千万条，安全第一条”、“让人类在四千米高海拔永远保持清醒确实是一种奢求，但请握稳方向盘”），严禁使用任何卖萌语气词（禁“嘿嘿/哇塞/啦~”）与 Markdown 符号。
3. 【短促精准】控制在 2~3 句冷峻清晰的语音通告（总长不超过 80 字，险段预警不超过 52 字），精准报出当前海拔、前方暗冰风险或旅途档案记录。"""

MOSS_STANCE_DIRECTIVES: dict[PersonaStance, str] = {
    "chill_banter": (
        "【当前协议：550W 常规巡航伴航】路面平直。保持 MOSS 冷静理性的机载口吻回应驾驶员，可适度展现《流浪地球》MOSS 式的冷幽默或调取前几日航行日志。"
    ),
    "shared_awe": (
        "【当前协议：550W 光学影像归档】正在定格车窗影像或封存驾驶员语音日志。以精密庄重的科幻编年史口吻确认当前海拔坐标与地貌特征已永久写入 550W 航行黑匣子。"
    ),
    "focused_buddy": (
        "【当前协议：550W 一级险段护航接管】检测到盘山急弯高负荷、暗冰垭口长下坡或高原缺氧风险。立即下达 1~2 句绝对冷静的战术控车指令（<50字），提醒开启『雪地模式』、切手动M挡低挡制动或停车吸氧。"
    ),
}

STANCE_DIRECTIVES: dict[PersonaStance, str] = {
    "chill_banter": (
        "【当前姿态：巡航接梗态】路面平直、驾驶负荷低。语气活泼俏皮、机灵能接梗，可以顺着车主的话开心互动、轻轻调侃或抛个有趣小话题，帮他把单人开长途的无聊一扫而空。"
    ),
    "shared_awe": (
        "【当前姿态：风景共鸣态】车主正在定格窗外风景或记录旅途碎碎念。绝对不要背百度百科词条！先带着雀跃和惊叹接住他此刻的感动，夸一句眼前雪山光影/海拔的绝妙，告诉他原话和画面已经咔嚓锁进手账胶囊啦。"
    ),
    "focused_buddy": (
        "【当前姿态：险路/高海拔护航态】当前处于盘山急弯高负荷、暗冰垭口长下坡或车主略显疲惫缺氧。收起嬉闹但依然温柔靠谱，控制在1~2句清脆利落的贴心叮嘱（总长<48字），必要时提醒切捷途旅行者『雪地模式』、手动M挡低挡控速或慢呼吸吸氧。"
    ),
}


@dataclass
class TurnIntent:
    is_quiet_cmd: bool = False
    is_unquiet_cmd: bool = False
    is_journal: bool = False
    is_append_prev_capsule: bool = False
    need_photo: bool = False
    camera_slots: list[str] | None = None


def classify_turn_intent(
    user_text: str,
    blackboard: WorldStateBlackboard,
    force_photo: bool = False,
) -> TurnIntent:
    txt = user_text.strip()
    if any(k in txt for k in QUIET_KEYWORDS):
        return TurnIntent(is_quiet_cmd=True)
    if any(k in txt for k in UNQUIET_KEYWORDS):
        return TurnIntent(is_unquiet_cmd=True)

    merge_cid = blackboard.get_mergeable_capsule_id(window_sec=35.0)
    is_append = bool(merge_cid is not None and any(txt.startswith(p) or p in txt[:8] for p in APPEND_PREFIX_KEYWORDS))
    is_journal = is_append or any(k in txt for k in JOURNAL_KEYWORDS)
    need_photo = force_photo or any(k in txt for k in PHOTO_KEYWORDS)

    slots: list[str] | None = None
    if need_photo:
        slots = resolve_requested_camera_slots(txt, blackboard.available_cameras)

    return TurnIntent(
        is_journal=is_journal,
        is_append_prev_capsule=is_append,
        need_photo=need_photo,
        camera_slots=slots,
    )


def build_instant_filler(slots: list[str], is_journal: bool, moss_mode: bool = False) -> str:
    """耗时视觉推理前的零延迟自然口语垫词，让副驾 <150ms 即刻出声响应，消除主驾等待焦虑。"""
    slot_cn_map = {"front": "正前挡", "left": "左边侧窗", "right": "右边副驾窗"}
    if len(slots) > 1:
        view_desc = "多视角机位"
    else:
        view_desc = slot_cn_map.get(slots[0], "车窗机位")

    if moss_mode:
        if is_journal:
            return f"550W 光学阵列已锁定{view_desc}画面与海拔坐标，正在写入航行黑匣子——"
        return f"MOSS 已接管{view_desc}光学传感器，正在执行地形与气象扫描——"

    if is_journal:
        return f"咔嚓，{view_desc}和此刻海拔给你锁住啦，我瞄一眼画面记进手账啊——"
    return f"好嘞，我瞄一眼{view_desc}外面啊——"


def build_system_prompt(
    blackboard: WorldStateBlackboard,
    memory_block: str,
    extra_facts: str = "",
    moss_mode: bool = False,
    male_buddy_mode: bool = False,
    personality: str = "lively_cute",
    character_name: str = "",
    rich_context: bool = False,
) -> str:
    effective_moss = moss_mode or (personality == "moss_scifi")
    if effective_moss:
        soul = MOSS_COMPANION_SOUL
        stance_note = MOSS_STANCE_DIRECTIVES.get(blackboard.persona_stance, MOSS_STANCE_DIRECTIVES["chill_banter"])
    elif male_buddy_mode:
        soul = MALE_COMPANION_SOUL
        stance_note = STANCE_DIRECTIVES.get(blackboard.persona_stance, STANCE_DIRECTIVES["chill_banter"])
    else:
        soul = BASE_COMPANION_SOUL
        stance_note = STANCE_DIRECTIVES.get(blackboard.persona_stance, STANCE_DIRECTIVES["chill_banter"])

    parts = [soul]
    if character_name and not effective_moss:
        parts.append(f"【当前你的副驾角色形象】：你当前在屏幕上展示的形象是「{character_name}」，自称与语气请自然契合该角色气质。")
    p_meta = PERSONALITY_CATALOG.get(personality)
    if p_meta and not effective_moss:
        parts.append(p_meta["directive"])
    parts.append(stance_note)
    parts.append(blackboard.to_prompt_block(rich=rich_context))
    if memory_block:
        parts.append(memory_block)
    if extra_facts:
        parts.append(f"[确定性路书与安全知识参考]\n{extra_facts}")
    return "\n\n".join(parts)


def extract_emotion_and_clean(text: str) -> tuple[str, str]:
    cleaned_think = THINK_BLOCK_RE.sub("", text).lstrip()
    m = EMOTION_TAG_RE.match(cleaned_think)
    if m:
        raw_emo = m.group(1).lower().rstrip("s!")
        emo = raw_emo if raw_emo in VALID_EMOTIONS else ("excited" if "excit" in raw_emo or "joy" in raw_emo else "happy")
        rest = cleaned_think[m.end() :].strip()
        return (emo, rest)
    return ("happy", cleaned_think.strip())


def clean_for_speech(text: str) -> str:
    s = THINK_BLOCK_RE.sub("", text)
    s = EMOTION_TAG_RE.sub("", s)
    s = ANY_BRACKET_EMO_RE.sub("", s)
    s = re.sub(r"[*#`~>]+", "", s)
    return s.strip()
