from __future__ import annotations

from pathlib import Path

from app.audio.asr_vocabulary import ASRVocabularyLexicon


def test_asr_vocab_phonetic_and_explicit_correction(tmp_path: Path) -> None:
    vocab_file = tmp_path / "asr_vocabulary.json"
    lex = ASRVocabularyLexicon(vocab_path=vocab_file)

    # 1. 只添加正确热词（无需枚举错别字），自动按拼音与平翘舌/前后鼻音纠偏
    lex.add_words_or_rules(
        raw_text="南迦巴瓦，鲁朗石锅鸡，捷途旅行者，CarPlay，理塘，莫斯->MOSS",
    )

    sample = "你好小度，前面去礼堂吃鲁郎石锅鸡看南家巴瓦，我的杰途旅行者连了car play呼叫莫斯"
    fixed = lex.apply(sample)
    assert "你好小豆" in fixed
    assert "去理塘" in fixed
    assert "鲁朗石锅鸡" in fixed
    assert "南迦巴瓦" in fixed
    assert "捷途旅行者" in fixed
    assert "CarPlay" in fixed
    assert "呼叫MOSS" in fixed


def test_asr_vocab_route_landmarks_and_persistence(tmp_path: Path) -> None:
    vocab_file = tmp_path / "asr_vocabulary.json"
    lex = ASRVocabularyLexicon(vocab_path=vocab_file)
    lex.sync_route_context_terms(
        ["折多山垭口", "新都桥镇", "东达山垭口(G318全线最高点)", "波密县(冰川之乡)"],
        vehicle_name="坦克三百",
    )

    # 平翘舌模糊纠正：泽多山 -> 折多山；同音纠正：东答山 -> 东达山
    assert lex.apply("泽多山崖口到东答山路况怎么样") == "折多山垭口到东达山路况怎么样"

    # 重新实例化检验 JSON 持久化与删除词条
    lex.add_words_or_rules(hotwords=["赛里木湖"], replacements={"那拉提草源": "那拉提草原"})
    lex2 = ASRVocabularyLexicon(vocab_path=vocab_file)
    assert "赛里木湖" in lex2.to_public_dict()["hotwords"]
    assert lex2.apply("前面去塞里木湖和那拉提草源") == "前面去赛里木湖和那拉提草原"

    lex2.remove_entry(word="赛里木湖", wrong_key="那拉提草源")
    assert "赛里木湖" not in lex2.to_public_dict()["hotwords"]
    assert "那拉提草源" not in lex2.to_public_dict()["replacements"]
