"""
TTS 专有词与多音字发音词库 (TTSPronunciationLexicon) 热加载、最长匹配与真实语音读音回归测试。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.audio.asr_vad import LocalASRVADService
from app.config import settings
from app.main import app
from app.tts import TTSPronunciationLexicon, TTSRouter


def test_pronunciation_lexicon_rules_and_hot_reload(tmp_path: Path) -> None:
    lex_file = tmp_path / "tts_pronunciation_lexicon.json"
    lex = TTSPronunciationLexicon(lex_file)
    assert lex_file.is_file()

    # 1. 验证 550W（含空格/大小写）、G318、川藏线、新都桥、折多山、刹车、调头、行车
    raw = "550W与550 w提示：沿G318川藏南线和川藏线进藏，过折多山与新都桥切勿急刹车或盲目调头，注意安全行车。"
    out = lex.apply(raw)
    assert "五五零W与五五零W" in out
    assert "沿G三一八川葬南线和川葬线进葬" in out
    assert "过哲多山与新督桥" in out
    assert "急沙车" in out
    assert "掉头" in out
    assert "形车" in out

    # 2. 验证外部直接编辑 JSON 文件保存后毫秒级自动热加载（无需重启服务）
    time.sleep(0.02)
    payload = {
        "custom_entries": {
            "黑牦牛": "黑毛牛",
            "邦达广场": "帮达广场",
        }
    }
    lex_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    hot_out = lex.apply("咱们的黑牦牛开到邦达广场啦！")
    assert "黑毛牛" in hot_out
    assert "帮达广场" in hot_out


@pytest.mark.asyncio
async def test_tts_router_applies_lexicon_to_audio_and_api(tmp_path: Path) -> None:
    if (Path(settings.sherpa_tts_model_dir) / "model.onnx").is_file() and (
        Path(settings.sherpa_asr_model_dir) / "tokens.txt"
    ).is_file():
        tts = TTSRouter(
            sherpa_tts_dir=settings.sherpa_tts_model_dir,
            local_cosyvoice_url="",
            voice_preset="xiaoyi",
            lexicon_path=tmp_path / "lex.json",
        )
        asr = LocalASRVADService(model_dir=settings.sherpa_asr_model_dir)
        asr.init_models()

        chunks = [b async for b, _m, _p in tts.synthesize_sentence_stream("550W护航，今天走G318川藏线！", network_tier="L3")]
        assert chunks and len(chunks[0]) > 8000
        heard, _ = await asr.transcribe_wav_bytes(chunks[0])
        # 读音准确读出“五五零W”与“川zàng线”后，SenseVoice 才会准确还原识别为“550W”和“川藏线”（未修正前会被读成 cáng 识别成“穿藏线”）
        assert "550" in heard
        assert "川藏线" in heard

    with TestClient(app) as client:
        r0 = client.get("/api/tts/lexicon")
        assert r0.status_code == 200 and r0.json()["ok"] is True

        r_add = client.post("/api/tts/lexicon", json={"entries": {"测试专名": "策试专名"}, "preview": False})
        assert r_add.status_code == 200
        assert r_add.json()["custom_entries"]["测试专名"] == "策试专名"

        r_del = client.delete("/api/tts/lexicon", params={"word": "测试专名"})
        assert r_del.status_code == 200
        assert "测试专名" not in r_del.json()["custom_entries"]
